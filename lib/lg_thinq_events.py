"""
LGThinQEvents
Push/event manager for the LG ThinQ Connect API (embedded AWS IoT Core).

Flow:
  1. GET /route                  -> AWS IoT Core MQTT endpoint (mqttServer)
  2. POST /client                -> register this clientId for push
  3. POST /client/certificate    -> submit a CSR, get a signed cert + topic list
     (key + cert are cached on disk so we DON'T re-register every restart —
      LG explicitly warns that excessive client creation gets your PAT blocked)
  4. mqtts:// connect to AWS IoT Core with the cert (mutual TLS)
  5. POST /event/{id} + POST /push/{id} per device to start the event stream
  6. on MQTT message -> on_event(device_id, report)

EVERYTHING here is best-effort. setup() never raises: on any failure it returns
False and the controller keeps polling exactly as before. Push is an
optimization layered on top of a working poll, never a hard dependency.

Dependencies: paho-mqtt, cryptography (keypair + CSR generation).

The /route, /client, /client/certificate, /event and /push paths, request
bodies (CLIENT_BODY, csr base64, expire 4464h) and the response envelope
({ response: { result: { certificatePem, subscriptions } } }) are aligned to
the official LG SDK (thinqconnect: thinq_api.py + mqtt_client.py). Where LG
uses the awsiot/awscrt mTLS client, this uses paho-mqtt (TLS) with the same
cert/key; behavior (clean_session=False, per-device event subscribe) matches.
"""

import json
import os
import re
import ssl
import threading
import time


class LGThinQEvents:
    def __init__(self, client, client_id, key_dir, logger,
                 on_event=None, on_push=None, broker=None):
        """
        client    LGThinQClient instance (REST)
        client_id the unique client id (same one used for REST)
        key_dir   directory to persist cert/key
        logger    standard logging.Logger
        on_event  callable(device_id, report)  — state delta
        on_push   callable(device_id, push)    — notification
        broker    future local-broker republish config {url, user, pass}
        """
        self.client = client
        self.client_id = client_id
        self.key_dir = key_dir
        self.logger = logger
        self.on_event = on_event or (lambda d, r: None)
        self.on_push = on_push or (lambda d, p: None)
        self.broker = broker or None  # not active yet

        self._mqtt = None
        self._broker_mqtt = None
        self.connected = False
        self._subscribed = set()   # device_ids with an active event subscription
        self._topics = []

    def _f(self, name):
        return os.path.join(self.key_dir, name)

    @staticmethod
    def _safe(v):
        return re.sub(r'[^a-zA-Z0-9]', '_', str(v))

    # ── Public API ─────────────────────────────────────────────────────────────

    def setup(self):
        """Bootstrap the whole push path. Returns True if MQTT is connected."""
        try:
            import paho.mqtt.client as mqtt  # noqa: F401
            from cryptography.hazmat.primitives import hashes  # noqa: F401
            self.logger.info('Push: dependencies loaded (paho-mqtt + cryptography) — starting bootstrap')
        except ImportError as e:
            self.logger.warning('Push disabled: missing dependency (%s). '
                                'Run install.sh / pip install. Falling back to polling.', e)
            return False

        try:
            # 1. Route -> MQTT endpoint
            route = self.client.get_route()
            server = route.get('mqttServer') or ''
            if not server:
                self.logger.warning('Push: no mqttServer in /route response — polling only')
                return False
            host, port = self._parse_server(server)

            # 2/3. Certificate (cached, or register fresh)
            creds = self._ensure_certificate()
            if not creds:
                self.logger.warning('Push: certificate provisioning failed — polling only')
                return False

            # 4. Connect MQTT (mutual TLS)
            self._connect(host, port, creds)

            # 5. Republish bridge (future external broker) — only if configured
            if self.broker and self.broker.get('url'):
                self._connect_broker()

            return self.connected
        except Exception as e:
            self.logger.warning('Push setup failed (%s) — falling back to polling', e)
            return False

    def subscribe_device(self, device_id):
        """Subscribe one device to events + push notifications. Best-effort."""
        try:
            try:
                self.client.subscribe_event(device_id)
            except Exception as e:
                # 1207 = already subscribed — benign, treat as success
                if not re.search(r'1207|Already subscribed', str(e), re.I):
                    raise
            self._subscribed.add(device_id)
            # Push (completion / parts) is optional — don't fail the event sub if it errors
            try:
                self.client.subscribe_push(device_id)
            except Exception as e:
                if not re.search(r'1207|Already subscribed', str(e), re.I):
                    self.logger.debug('push sub failed for %s: %s', device_id, e)
            self.logger.info('Push: subscribed events for %s', device_id)
            return True
        except Exception as e:
            self.logger.warning('Push: event subscribe failed for %s — %s', device_id, e)
            return False

    def renew(self, device_ids=None):
        """Re-subscribe all known devices. LG event subscriptions are time-limited
        and silently expire, so this must run periodically (driven by long poll)."""
        if not self.connected:
            return
        ids = device_ids if device_ids else list(self._subscribed)
        for dev_id in ids:
            try:
                self.client.subscribe_event(dev_id)
            except Exception as e:
                self.logger.debug('Push: renew failed for %s — %s', dev_id, e)
        self.logger.debug('Push: renewed %d event subscription(s)', len(ids))

    def disconnect(self):
        self.connected = False
        # Mirror the SDK: best-effort DELETE /client so we don't leak registrations.
        try:
            threading.Thread(target=self._safe_delete_client, daemon=True).start()
        except Exception:
            pass
        if self._mqtt:
            try:
                self._mqtt.loop_stop()
                self._mqtt.disconnect()
            except Exception:
                pass
            self._mqtt = None
        if self._broker_mqtt:
            try:
                self._broker_mqtt.loop_stop()
                self._broker_mqtt.disconnect()
            except Exception:
                pass
            self._broker_mqtt = None

    def _safe_delete_client(self):
        try:
            self.client.delete_client()
        except Exception:
            pass

    # ── Certificate provisioning ───────────────────────────────────────────────

    def _ensure_certificate(self):
        safe = self._safe(self.client_id)
        key_file = self._f('thinq_mqtt_%s.key' % safe)
        cert_file = self._f('thinq_mqtt_%s.crt' % safe)
        sub_file = self._f('thinq_mqtt_%s.subs.json' % safe)

        # Reuse cached cert/key if present — avoids re-registering the client.
        try:
            if os.path.exists(key_file) and os.path.exists(cert_file):
                subs = []
                try:
                    with open(sub_file, 'r') as f:
                        subs = json.load(f)
                except Exception:
                    pass
                self.logger.info('Push: using cached MQTT certificate')
                return {'key_file': key_file, 'cert_file': cert_file, 'subscriptions': subs}
        except Exception as e:
            self.logger.debug('Push: cached cert read failed — %s', e)

        # Fresh registration: keypair -> CSR -> signed cert.
        self.logger.info('Push: registering new MQTT client certificate...')
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, 'lg_thinq'),  # matches SDK
            ]))
            .sign(key, hashes.SHA512())                               # matches SDK
        )
        csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode('ascii')
        key_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ).decode('ascii')

        # LG wants the base64 body ONLY — strip the PEM armor and all newlines.
        csr_base64 = re.sub(r'-+BEGIN CERTIFICATE REQUEST-+', '', csr_pem)
        csr_base64 = re.sub(r'-+END CERTIFICATE REQUEST-+', '', csr_base64)
        csr_base64 = re.sub(r'\s+', '', csr_base64)

        try:
            self.client.register_client()
        except Exception as e:
            self.logger.debug('Push: /client register returned %s (continuing to cert step)', e)

        cert_resp = self.client.register_certificate(csr_base64)
        result = cert_resp.get('result') or cert_resp
        cert_pem = result.get('certificatePem')
        subs = result.get('subscriptions') or []
        if not cert_pem:
            raise RuntimeError('no certificatePem in /client/certificate response')

        try:
            os.makedirs(self.key_dir, exist_ok=True)
            with open(key_file, 'w') as f:
                f.write(key_pem)
            os.chmod(key_file, 0o600)
            with open(cert_file, 'w') as f:
                f.write(cert_pem)
            os.chmod(cert_file, 0o600)
            with open(sub_file, 'w') as f:
                json.dump(subs, f)
        except Exception as e:
            self.logger.warning('Push: could not cache certificate — %s', e)
            # paho needs file paths for TLS; if we couldn't persist, bail.
            return None

        return {'key_file': key_file, 'cert_file': cert_file, 'subscriptions': subs}

    # ── MQTT connection ────────────────────────────────────────────────────────

    def _connect(self, host, port, creds):
        import paho.mqtt.client as mqtt

        connected_evt = threading.Event()

        # clean_session=False matches SDK (persistent session)
        c = mqtt.Client(client_id=self.client_id, clean_session=False)
        self._mqtt = c

        ca_file = self._load_ca()
        # AWS IoT Core server certs chain to roots (Amazon Root CA 1 /
        # Starfield) that are in the system trust store, so cert_reqs stays
        # CERT_REQUIRED and verifies against the system store when no CA file
        # is bundled. Drop keys/AmazonRootCA1.pem to pin explicitly.
        c.tls_set(
            ca_certs=ca_file,  # None -> system store
            certfile=creds['cert_file'],
            keyfile=creds['key_file'],
            cert_reqs=ssl.CERT_REQUIRED,
            tls_version=ssl.PROTOCOL_TLS_CLIENT if hasattr(ssl, 'PROTOCOL_TLS_CLIENT') else ssl.PROTOCOL_TLS,
        )
        c.reconnect_delay_set(min_delay=5, max_delay=30)

        topics = creds.get('subscriptions') or ['app/clients/%s/#' % self.client_id]
        self._topics = topics

        def on_connect(client, userdata, flags, rc):
            if rc == 0:
                self.connected = True
                self.logger.info('Push: connected to AWS IoT Core (%s:%d)', host, port)
                for t in topics:
                    try:
                        client.subscribe(t, qos=0)
                        self.logger.info('Push: listening on %s', t)
                    except Exception as e:
                        self.logger.warning('Push: subscribe %s failed — %s', t, e)
                connected_evt.set()
            else:
                self.logger.warning('Push: MQTT connect failed rc=%s', rc)
                connected_evt.set()

        def on_message(client, userdata, msg):
            self._on_message(msg.topic, msg.payload)

        def on_disconnect(client, userdata, rc):
            self.connected = False
            if rc != 0:
                self.logger.debug('Push: MQTT disconnected (rc=%s), auto-reconnecting...', rc)

        c.on_connect = on_connect
        c.on_message = on_message
        c.on_disconnect = on_disconnect

        c.connect_async(host, port, keepalive=60)
        c.loop_start()

        # Don't hang the controller forever if the broker never answers.
        connected_evt.wait(timeout=25)
        return self.connected

    def _on_message(self, topic, payload):
        try:
            msg = json.loads(payload.decode('utf-8'))
        except Exception:
            return

        # Optional future republish to a local broker (verbatim).
        self._republish(topic, payload)

        # ThinQ Connect event/push envelopes both carry deviceId + a body.
        body = msg.get('event') or msg.get('push') or msg
        device_id = body.get('deviceId') or msg.get('deviceId')
        if not device_id:
            return

        report = body.get('report') or (msg.get('event') or {}).get('report')
        if report:
            try:
                self.on_event(device_id, report)
            except Exception as e:
                self.logger.debug('Push: on_event handler error — %s', e)
        elif msg.get('push') or body.get('pushType'):
            try:
                self.on_push(device_id, body)
            except Exception as e:
                self.logger.debug('Push: on_push handler error — %s', e)

    # ── Future: external local broker republish (config-gated, inert) ────────

    def _connect_broker(self):
        try:
            import paho.mqtt.client as mqtt
            from urllib.parse import urlparse
            u = urlparse(self.broker['url'])
            b = mqtt.Client()
            if self.broker.get('user'):
                b.username_pw_set(self.broker['user'], self.broker.get('pass') or '')
            self._broker_mqtt = b
            b.connect_async(u.hostname, u.port or 1883, keepalive=60)
            b.loop_start()
            self.logger.info('Push: bridging to local broker %s', self.broker['url'])
        except Exception as e:
            self.logger.warning('Push: local broker connect failed — %s', e)

    def _republish(self, topic, payload):
        b = self._broker_mqtt
        if not b or not b.is_connected():
            return
        try:
            b.publish('lg-thinq/' + topic, payload)
        except Exception:
            pass

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _load_ca(self):
        # Try the runtime key dir, then the install dir's keys/ (where
        # install.sh drops it). If neither exists, returning None lets paho
        # verify against the system CA store (includes Amazon Root CA 1).
        candidates = [
            self._f('AmazonRootCA1.pem'),
            os.path.join(os.getcwd(), 'keys', 'AmazonRootCA1.pem'),
        ]
        for f in candidates:
            try:
                if os.path.exists(f):
                    return f
            except Exception:
                pass
        return None

    @staticmethod
    def _parse_server(server):
        """PAT API returns "mqtts://host:port". Tolerate ssl:// or bare host.
        No -ats rewriting: the returned host is canonical."""
        s = str(server).strip()
        s = re.sub(r'^(mqtts|ssl)://', '', s)
        if ':' in s:
            host, _, port = s.rpartition(':')
            try:
                return host, int(port)
            except ValueError:
                return s, 8883
        return s, 8883
