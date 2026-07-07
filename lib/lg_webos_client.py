"""
LGWebOSClient
Local WebSocket (SSAP) client for LG webOS TVs.
Connects to wss://TV_IP:3001 (modern TVs) with ws://TV_IP:3000 fallback,
pairs on first use (shows dialog on TV), persists the client key so future
connections skip the dialog.

Dependency: websocket-client (synchronous; a reader thread dispatches replies).
"""

import json
import os
import re
import socket
import ssl
import threading
import time

import websocket  # websocket-client

SSAP = {
    'POWER_OFF':      'ssap://system/turnOff',
    'VOLUME_GET':     'ssap://audio/getVolume',
    'VOLUME_SET':     'ssap://audio/setVolume',
    'VOLUME_UP':      'ssap://audio/volumeUp',
    'VOLUME_DOWN':    'ssap://audio/volumeDown',
    'MUTE_SET':       'ssap://audio/setMute',
    'INPUT_LIST':     'ssap://tv/getExternalInputList',
    'INPUT_SET':      'ssap://tv/switchInput',
    'APP_FOREGROUND': 'ssap://com.webos.applicationManager/getForegroundAppInfo',
    'APP_LAUNCH':     'ssap://com.webos.applicationManager/launch',
    'MEDIA_PLAY':     'ssap://media.controls/play',
    'MEDIA_PAUSE':    'ssap://media.controls/pause',
    'MEDIA_STOP':     'ssap://media.controls/stop',
    'CHANNEL_UP':     'ssap://tv/channelUp',
    'CHANNEL_DOWN':   'ssap://tv/channelDown',
    'SW_INFO':        'ssap://com.webos.service.update/getCurrentSWInformation',
}

PAIRING = {
    'pairingType': 'PROMPT',
    'manifest': {
        'manifestVersion': 1,
        'appType': 'WEBOS_TV',
        'appId': 'com.udi.lg-thinq.ns',
        'vendorId': 'com.udi',
        'permissions': [
            'CONTROL_AUDIO', 'CONTROL_INPUT_TV', 'CONTROL_POWER',
            'READ_APP_STATUS', 'READ_CURRENT_CHANNEL', 'READ_INPUT_DEVICE_LIST',
            'READ_INSTALLED_APPS', 'READ_RUNNING_APPS', 'READ_TV_CHANNEL_LIST',
            'READ_VOLUME', 'WRITE_NOTIFICATION_TOAST',
        ],
    },
}


class _Pending:
    __slots__ = ('event', 'payload', 'error')

    def __init__(self):
        self.event = threading.Event()
        self.payload = None
        self.error = None


class LGWebOSClient:
    def __init__(self, tv_ip, key_dir, logger, broadcast_addr=None):
        self.tv_ip = tv_ip
        self.key_dir = key_dir
        self.logger = logger
        self.broadcast_addr = broadcast_addr
        self._ws = None
        self._reader = None
        self._msg_id = 1
        self._msg_lock = threading.Lock()
        self._pending = {}
        self._connected = False
        self._connect_lock = threading.Lock()
        self._client_key = self._load_key()

    # ── Key persistence ──────────────────────────────────────────────────────

    def _key_file(self):
        safe = re.sub(r'[^a-zA-Z0-9]', '_', self.tv_ip)
        return os.path.join(self.key_dir, 'tv_%s.key' % safe)

    def _load_key(self):
        try:
            kf = self._key_file()
            if os.path.exists(kf):
                with open(kf, 'r') as f:
                    return f.read().strip()
        except Exception:
            pass
        return None

    def _save_key(self, k):
        try:
            os.makedirs(self.key_dir, exist_ok=True)
            with open(self._key_file(), 'w') as f:
                f.write(k)
            self._client_key = k
        except Exception as e:
            self.logger.warning('Could not save TV key: %s', e)

    # ── Connection ───────────────────────────────────────────────────────────

    @property
    def is_connected(self):
        return self._connected

    def connect(self, timeout=15.0):
        with self._connect_lock:
            if self._connected:
                return
            # Modern webOS TVs (most models from recent years) require secure
            # WebSocket on port 3001 and have disabled the legacy unencrypted
            # port 3000 entirely. Try wss://3001 first, then fall back to
            # ws://3000 for older TVs that still support the legacy port.
            try:
                self._try_connect('wss', 3001, timeout)
            except Exception as e:
                self.logger.debug('webOS TV %s: wss://3001 failed (%s), trying ws://3000',
                                  self.tv_ip, e)
                self._try_connect('ws', 3000, timeout)

    def _try_connect(self, scheme, port, timeout):
        url = '%s://%s:%d' % (scheme, self.tv_ip, port)
        sslopt = None
        if scheme == 'wss':
            # LG TVs use self-signed certs
            sslopt = {'cert_reqs': ssl.CERT_NONE, 'check_hostname': False}

        try:
            ws = websocket.create_connection(url, timeout=timeout, sslopt=sslopt)
        except Exception as e:
            raise RuntimeError('TV WS error (%s:%d): %s' % (scheme, port, e))

        self._ws = ws

        # Register / pair
        payload = dict(PAIRING)
        if self._client_key:
            payload['client-key'] = self._client_key
        ws.send(json.dumps({'type': 'register', 'id': 'reg', 'payload': payload}))

        # Wait for registration result. First reply may be type=response
        # (PROMPT shown on TV) followed by type=registered once accepted.
        deadline = time.time() + timeout
        ws.settimeout(max(1.0, timeout))
        while time.time() < deadline:
            try:
                raw = ws.recv()
            except Exception as e:
                self._close_ws()
                raise RuntimeError('TV connect timeout (%s:%d): %s' % (scheme, port, e))
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get('id') != 'reg':
                continue
            mtype = msg.get('type')
            if mtype == 'registered':
                k = (msg.get('payload') or {}).get('client-key')
                if k and k != self._client_key:
                    self._save_key(k)
                self._connected = True
                self.logger.info('webOS TV %s connected via %s:%d', self.tv_ip, scheme, port)
                self._start_reader()
                return
            if mtype == 'error':
                self._close_ws()
                raise RuntimeError('webOS registration error: %s' % msg.get('error'))
            # type == 'response' -> pairing prompt shown; keep waiting

        self._close_ws()
        raise RuntimeError('TV connect timeout (%s:%d)' % (scheme, port))

    def _start_reader(self):
        self._ws.settimeout(1.0)
        t = threading.Thread(target=self._read_loop, daemon=True,
                             name='webos-%s' % self.tv_ip)
        self._reader = t
        t.start()

    def _read_loop(self):
        ws = self._ws
        while self._connected and self._ws is ws:
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            except Exception:
                break
            if raw is None or raw == '':
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            self._dispatch(msg)
        # socket closed / errored
        if self._ws is ws:
            self._connected = False
            self._ws = None
            for mid, p in list(self._pending.items()):
                p.error = RuntimeError('WebSocket closed')
                p.event.set()
                self._pending.pop(mid, None)

    def _dispatch(self, msg):
        mid = str(msg.get('id', ''))
        p = self._pending.get(mid)
        if not p:
            return
        if msg.get('type') == 'error':
            p.error = RuntimeError(msg.get('error') or 'SSAP error')
        else:
            p.payload = msg.get('payload') or {}
        p.event.set()
        self._pending.pop(mid, None)

    def disconnect(self):
        self._connected = False
        self._close_ws()

    def _close_ws(self):
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

    def request(self, uri, payload=None, timeout=8.0):
        if not self._connected or not self._ws:
            raise RuntimeError('Not connected')
        with self._msg_lock:
            mid = str(self._msg_id)
            self._msg_id += 1
        p = _Pending()
        self._pending[mid] = p
        try:
            self._ws.send(json.dumps({'type': 'request', 'id': mid,
                                      'uri': uri, 'payload': payload or {}}))
        except Exception:
            self._pending.pop(mid, None)
            raise
        if not p.event.wait(timeout):
            self._pending.pop(mid, None)
            raise RuntimeError('SSAP timeout: %s' % uri)
        if p.error:
            raise p.error
        return p.payload or {}

    # ── Commands ─────────────────────────────────────────────────────────────

    def get_software_info(self):
        return self.request(SSAP['SW_INFO'])

    def turn_off(self):
        return self.request(SSAP['POWER_OFF'])

    def get_volume(self):
        return self.request(SSAP['VOLUME_GET'])

    def set_volume(self, v):
        v = max(0, min(100, int(round(float(v)))))
        return self.request(SSAP['VOLUME_SET'], {'volume': v})

    def volume_up(self):
        return self.request(SSAP['VOLUME_UP'])

    def volume_down(self):
        return self.request(SSAP['VOLUME_DOWN'])

    def set_mute(self, mute):
        return self.request(SSAP['MUTE_SET'], {'mute': bool(mute)})

    def get_input_list(self):
        return self.request(SSAP['INPUT_LIST'])

    def set_input(self, input_id):
        return self.request(SSAP['INPUT_SET'], {'inputId': input_id})

    def get_foreground_app(self):
        return self.request(SSAP['APP_FOREGROUND'])

    def launch_app(self, app_id, params=None):
        body = {'id': app_id}
        if params:
            body.update(params)
        return self.request(SSAP['APP_LAUNCH'], body)

    def media_play(self):
        return self.request(SSAP['MEDIA_PLAY'])

    def media_pause(self):
        return self.request(SSAP['MEDIA_PAUSE'])

    def media_stop(self):
        return self.request(SSAP['MEDIA_STOP'])

    def channel_up(self):
        return self.request(SSAP['CHANNEL_UP'])

    def channel_down(self):
        return self.request(SSAP['CHANNEL_DOWN'])

    # ── Wake-on-LAN ──────────────────────────────────────────────────────────

    @staticmethod
    def _build_magic_packet(mac):
        hex_mac = re.sub(r'[:\-\s]', '', mac)
        if not re.fullmatch(r'[0-9a-fA-F]{12}', hex_mac):
            raise ValueError('Invalid MAC: %s' % mac)
        mac_bytes = bytes.fromhex(hex_mac)
        return b'\xff' * 6 + mac_bytes * 16

    @staticmethod
    def _subnet_broadcast(ip):
        """Derive the directed subnet broadcast (e.g. 10.100.100.72 ->
        10.100.100.255) assuming a /24. Many routers drop 255.255.255.255 but
        forward directed broadcasts, so this is the address that actually
        works on most networks."""
        m = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)\.\d+', ip or '')
        return '%s.%s.%s.255' % (m.group(1), m.group(2), m.group(3)) if m else None

    @staticmethod
    def _send_packet(pkt, addr, port):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(pkt, (addr, port))
            finally:
                sock.close()
        except Exception:
            pass  # best-effort

    @classmethod
    def wake_on_lan(cls, mac, tv_ip=None, broadcast_addr=None):
        """Send the magic packet to several targets to maximize the chance it
        lands: the configured/derived subnet broadcast (most reliable), the
        global broadcast 255.255.255.255 (simple flat networks), and the TV's
        own IP (helps if it's still in the ARP cache), on WoL ports 9 and 7."""
        pkt = cls._build_magic_packet(mac)
        targets = []
        subnet = broadcast_addr or cls._subnet_broadcast(tv_ip)
        if subnet:
            targets.append(subnet)
        targets.append('255.255.255.255')
        if tv_ip and tv_ip not in targets:
            targets.append(tv_ip)
        for addr in targets:
            cls._send_packet(pkt, addr, 9)
            cls._send_packet(pkt, addr, 7)

    def wake_and_connect(self, mac, wol_wait=12.0, connect_timeout=20.0):
        if self._connected:
            return
        if mac:
            bcast = self.broadcast_addr or None
            self.logger.info('Sending WoL to %s (tvIp=%s, broadcast=%s)',
                             mac, self.tv_ip,
                             bcast or self._subnet_broadcast(self.tv_ip) or '255.255.255.255')
            try:
                LGWebOSClient.wake_on_lan(mac, self.tv_ip, bcast)
            except Exception as e:
                self.logger.warning('WoL failed: %s', e)
            time.sleep(wol_wait)
        self.connect(connect_timeout)
