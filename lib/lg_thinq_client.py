"""
LGThinQClient
REST client for the LG ThinQ Connect Personal Access Token API.
Reference: https://smartsolution.developer.lge.com/en/apiManage/thinq_connect

Region-based base URLs:
  America:                       https://api-aic.lgthinq.com
  Europe, Middle East, Africa:   https://api-eic.lgthinq.com
  South Asia, East Asia Pacific: https://api-kic.lgthinq.com

Required headers (smartsolution.developer.lge.com PAT API):
  Authorization:  Bearer <PAT>          (from https://connect-pat.lgthinq.com)
  x-country:      <countryCode>          (e.g. "US")
  x-message-id:   <22-char base64url>    (unique per request)
  x-client-id:    <unique client id>     (any unique string per client)
  x-api-key:      v6GFvkweNo7DK7yD3ylIZ9w52aKBU0eJ7wLXkSR3  (fixed public key)
"""

import base64
import datetime
import json
import os

import requests

# Country code -> regional base URL
_AIC = 'https://api-aic.lgthinq.com'
_EIC = 'https://api-eic.lgthinq.com'
_KIC = 'https://api-kic.lgthinq.com'

REGION_MAP = {
    # America
    'US': _AIC, 'CA': _AIC, 'MX': _AIC, 'BR': _AIC,
    'AR': _AIC, 'CL': _AIC, 'CO': _AIC, 'PE': _AIC,
    # Europe / Middle East / Africa
    'GB': _EIC, 'DE': _EIC, 'FR': _EIC, 'IT': _EIC, 'ES': _EIC,
    'NL': _EIC, 'BE': _EIC, 'SE': _EIC, 'NO': _EIC, 'DK': _EIC,
    'FI': _EIC, 'PL': _EIC, 'PT': _EIC, 'AT': _EIC, 'CH': _EIC,
    'IE': _EIC, 'ZA': _EIC, 'AE': _EIC, 'SA': _EIC, 'TR': _EIC,
    # South Asia / East Asia / Pacific
    'KR': _KIC, 'JP': _KIC, 'CN': _KIC, 'AU': _KIC, 'NZ': _KIC,
    'IN': _KIC, 'SG': _KIC, 'TH': _KIC, 'MY': _KIC, 'ID': _KIC,
    'PH': _KIC, 'VN': _KIC, 'HK': _KIC, 'TW': _KIC,
}

API_KEY = 'v6GFvkweNo7DK7yD3ylIZ9w52aKBU0eJ7wLXkSR3'


def get_base_url(country_code):
    """Default to America if country not in map."""
    return REGION_MAP.get((country_code or '').upper(), _AIC)


def message_id():
    """Match the official SDK: url-safe base64 of 16 random bytes, no padding, 22 chars."""
    return base64.urlsafe_b64encode(os.urandom(16)).decode('ascii').rstrip('=')[:22]


class LGThinQClient:
    def __init__(self, access_token, client_id, country_code='US'):
        if not access_token:
            raise ValueError('accessToken required')
        if not client_id:
            raise ValueError('clientId required')
        self.access_token = access_token
        self.client_id = client_id
        self.country_code = country_code.upper()
        self.base_url = get_base_url(self.country_code)
        self._session = requests.Session()

    # ── Low-level ────────────────────────────────────────────────────────────

    def _headers(self, extra=None):
        h = {
            'Authorization': 'Bearer ' + self.access_token,
            'x-country': self.country_code,
            'x-message-id': message_id(),
            'x-client-id': self.client_id,
            'x-api-key': API_KEY,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }
        if extra:
            h.update(extra)
        return h

    def _request(self, method, path, body=None, extra_headers=None):
        url = self.base_url + path
        resp = self._session.request(
            method, url,
            headers=self._headers(extra_headers),
            data=json.dumps(body) if body is not None else None,
            timeout=30,
        )
        try:
            parsed = resp.json()
        except ValueError:
            raise RuntimeError('Bad JSON (HTTP %d): %s' % (resp.status_code, resp.text[:200]))
        if 200 <= resp.status_code < 300:
            return parsed
        raise RuntimeError('HTTP %d: %s' % (resp.status_code, json.dumps(parsed)))

    def _get(self, path, extra=None):
        return self._request('GET', path, None, extra)

    def _post(self, path, body, extra=None):
        return self._request('POST', path, body, extra)

    def _delete(self, path, body=None, extra=None):
        return self._request('DELETE', path, body, extra)

    # ── Devices ──────────────────────────────────────────────────────────────
    # PAT API envelope: { messageId, timestamp, response: [...] }
    # response is an array of devices for /devices, object for status/profile.

    def get_device_list(self):
        r = self._get('/devices')
        resp = r.get('response')
        return resp if isinstance(resp, list) else []

    def get_device_status(self, device_id):
        r = self._get('/devices/%s/state' % device_id)
        return r.get('response') or {}

    def get_device_profile(self, device_id):
        r = self._get('/devices/%s/profile' % device_id)
        return r.get('response') or {}

    def control_device(self, device_id, body):
        # x-conditional-control is only for device control (per the LG SDK).
        r = self._post('/devices/%s/control' % device_id, body,
                       {'x-conditional-control': 'true'})
        return r.get('response') or {}

    # ── Energy ───────────────────────────────────────────────────────────────

    def get_energy_profile(self, device_id):
        r = self._get('/devices/energy/%s/profile' % device_id)
        return r.get('response') or {}

    def get_energy_usage(self, device_id, period='DAILY', start_date=None, end_date=None):
        today = datetime.datetime.utcnow().strftime('%Y%m%d')
        start = start_date or today
        end = end_date or today
        path = ('/devices/energy/%s/usage?period=%s&startDate=%s&endDate=%s'
                % (device_id, period, start, end))
        r = self._get(path)
        return r.get('response') or {}

    def validate_credentials(self):
        try:
            self.get_device_list()
            return {'ok': True}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    # ── Event / Push / Client (MQTT push) ───────────────────────────────────
    # Paths/bodies verified against the official LG SDK (thinqconnect):
    #   thinq_api.py  -> endpoints + envelope ({ response: {...} })
    #   mqtt_client.py -> CLIENT_BODY, certificate body, expire body
    # Called only from lib/lg_thinq_events.py, which treats any failure as
    # "push unavailable" and falls back to polling.

    _OP = {'x-service-phase': 'OP'}
    _CLIENT_BODY = {'type': 'MQTT', 'service-code': 'SVC202',
                    'device-type': '607', 'allowExist': True}

    def get_route(self):
        """GET /route -> response: { mqttServer: "mqtts://host:port", apiServer }"""
        r = self._get('/route', self._OP)
        return r.get('response') or {}

    def register_client(self):
        """POST /client — register this client for MQTT push (SDK CLIENT_BODY)."""
        r = self._post('/client', dict(self._CLIENT_BODY), self._OP)
        return r.get('response') or {}

    def delete_client(self):
        """DELETE /client — used on graceful disconnect (same body)."""
        r = self._delete('/client', dict(self._CLIENT_BODY), self._OP)
        return r.get('response') or {}

    def register_certificate(self, csr_base64):
        """POST /client/certificate — submit base64 CSR body (NO PEM armor/newlines).
        response: { result: { certificatePem, subscriptions: [topic, ...] } }"""
        body = {'service-code': 'SVC202', 'csr': csr_base64}
        r = self._post('/client/certificate', body, self._OP)
        return r.get('response') or {}

    # Event subscription (status changes). Note the /subscribe + /unsubscribe
    # suffixes and the expire body (4464 HOUR ~= 186 days) from the SDK.
    def subscribe_event(self, device_id):
        r = self._post('/event/%s/subscribe' % device_id,
                       {'expire': {'unit': 'HOUR', 'timer': 4464}}, self._OP)
        return r.get('response') or {}

    def unsubscribe_event(self, device_id):
        r = self._delete('/event/%s/unsubscribe' % device_id, None, self._OP)
        return r.get('response') or {}

    # Push notifications (cycle complete / parts) — /subscribe + /unsubscribe.
    def subscribe_push(self, device_id):
        r = self._post('/push/%s/subscribe' % device_id, {}, self._OP)
        return r.get('response') or {}

    def unsubscribe_push(self, device_id):
        r = self._delete('/push/%s/unsubscribe' % device_id, None, self._OP)
        return r.get('response') or {}

    def list_push(self):
        r = self._get('/push', self._OP)
        return r.get('response') or {}

    def get_base_url_str(self):
        return self.base_url
