import logging

import udi_interface

from lib.lg_webos_client import LGWebOSClient
from .lg_appliance_base import extract_value

LOGGER = logging.getLogger(__name__)

# webOS app ID -> ISY GV3 index (must match TVAPP-N in NLS)
APP_INDEX = {
    'com.webos.app.livetv':        1,
    'youtube.leanback.v4':         2,
    'netflix':                     3,
    'amazon':                      4,
    'com.disney.disneyplus-prod':  5,
    'hulu':                        6,
    'com.apple.appletv':           7,
    'com.webos.app.hdmi1':         8,
    'com.webos.app.hdmi2':         9,
    'com.webos.app.hdmi3':         10,
    'com.webos.app.hdmi4':         11,
}


class LGTVNode(udi_interface.Node):
    id = 'LG_TV'

    drivers = [
        {'driver': 'ST',   'value': 0, 'uom': 2},   # Power
        {'driver': 'VOLM', 'value': 0, 'uom': 56},  # Volume 0-100
        {'driver': 'GV1',  'value': 0, 'uom': 2},   # Muted
        {'driver': 'GV2',  'value': 0, 'uom': 25},  # Input index
        {'driver': 'GV3',  'value': 0, 'uom': 25},  # Foreground app index
        {'driver': 'ERR',  'value': 0, 'uom': 2},
    ]

    def __init__(self, polyglot, primary, address, name,
                 device_id=None, tv_ip=None, mac_addr=None, key_dir=None,
                 broadcast_addr=None):
        super().__init__(polyglot, primary, address, name)
        self.device_id_tv = device_id  # NOT device_id — TVs never use the cloud API
        self.tv_ip = tv_ip
        self.mac_addr = mac_addr
        self.key_dir = key_dir
        self.broadcast_addr = broadcast_addr

        self._ws_client = None
        self._input_list = []
        self._caps = None  # populated after first successful connect

    # ── WebSocket client ──────────────────────────────────────────────────────

    def _client(self):
        if not self.tv_ip:
            return None
        if not self._ws_client or self._ws_client.tv_ip != self.tv_ip:
            if self._ws_client:
                self._ws_client.disconnect()
            self._ws_client = LGWebOSClient(self.tv_ip, self.key_dir, LOGGER,
                                            self.broadcast_addr)
        return self._ws_client

    def _ensure_connected(self):
        c = self._client()
        if not c:
            raise RuntimeError('No local IP set for TV "%s" — add LG_TV_1_IP '
                               'to Custom Parameters' % self.name)
        if not c.is_connected:
            c.connect(10.0)
        self._fetch_caps_if_needed(c)
        return c

    def _fetch_caps_if_needed(self, c):
        if self._caps:
            return
        try:
            sw = c.get_software_info()
            self._caps = {
                'modelName': sw.get('modelName', 'Unknown'),
                'majorVersion': sw.get('majorVersion', '?'),
                'minorVersion': sw.get('minorVersion', '?'),
            }
            LOGGER.info('TV "%s" — model: %s, webOS: %s.%s', self.name,
                        self._caps['modelName'], self._caps['majorVersion'],
                        self._caps['minorVersion'])
        except Exception as e:
            LOGGER.warning('TV "%s": could not read software info — %s', self.name, e)
            self._caps = {'modelName': 'Unknown', 'majorVersion': '?',
                          'minorVersion': '?'}

    def disconnect(self):
        if self._ws_client:
            self._ws_client.disconnect()
            self._ws_client = None

    # ── Status refresh (called by controller polling) ────────────────────────

    def refresh_status(self):
        c = self._client()
        if not c:
            return

        if not c.is_connected:
            try:
                c.connect(5.0)
            except Exception:
                self.setDriver('ST', 0)
                self.reportDrivers()
                return

        # Fetch model/capability info on first successful connection
        self._fetch_caps_if_needed(c)

        self.setDriver('ST', 100)

        try:
            v = c.get_volume()
            if v.get('volume') is not None:
                self.setDriver('VOLM', v['volume'])
            if v.get('muted') is not None:
                self.setDriver('GV1', 1 if v['muted'] else 0)
        except Exception as e:
            LOGGER.debug('TV getVolume: %s', e)

        try:
            app = c.get_foreground_app()
            self.setDriver('GV3', APP_INDEX.get(app.get('appId') or '', 0))
        except Exception as e:
            LOGGER.debug('TV getForegroundApp: %s', e)

        self.setDriver('ERR', 0)
        self.reportDrivers()

    # ── Commands ──────────────────────────────────────────────────────────────

    def cmd_don(self, command=None):
        c = self._client()
        if not c:
            LOGGER.warning('TV %s: no IP set', self.name)
            return
        try:
            c.wake_and_connect(self.mac_addr, 12.0, 20.0)
            self.setDriver('ST', 100)
            self.setDriver('ERR', 0)
            self.reportDrivers()
            try:
                self.refresh_status()
            except Exception:
                pass
        except Exception as e:
            LOGGER.warning('TV DON: %s', e)
            self.setDriver('ERR', 1)
            self.reportDrivers()

    def cmd_dof(self, command=None):
        try:
            c = self._ensure_connected()
            c.turn_off()
            self.setDriver('ST', 0)
            self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV DOF: %s', e)

    def cmd_brt(self, command=None):
        try:
            c = self._ensure_connected()
            c.volume_up()
            v = c.get_volume()
            if v.get('volume') is not None:
                self.setDriver('VOLM', v['volume'])
                self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV BRT: %s', e)

    def cmd_dim(self, command=None):
        try:
            c = self._ensure_connected()
            c.volume_down()
            v = c.get_volume()
            if v.get('volume') is not None:
                self.setDriver('VOLM', v['volume'])
                self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV DIM: %s', e)

    def cmd_mute(self, command=None):
        try:
            c = self._ensure_connected()
            v = c.get_volume()
            muted = not bool(v.get('muted', False))
            c.set_mute(muted)
            self.setDriver('GV1', 1 if muted else 0)
            self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV MUTE: %s', e)

    def cmd_set_volume(self, command):
        raw = extract_value(command)
        LOGGER.info('TV SET_VOLUME: raw command=%s extracted=%s', command, raw)
        try:
            vol = max(0, min(100, int(float(raw))))
        except (TypeError, ValueError):
            vol = 0
        try:
            c = self._ensure_connected()
            resp = c.set_volume(vol)
            LOGGER.info('TV SET_VOLUME: sent %d, TV responded %s', vol, resp)
            self.setDriver('VOLM', vol)
            self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV SET_VOLUME failed: %s', e)

    def cmd_set_input(self, command):
        raw = extract_value(command)
        try:
            idx = int(float(raw))
        except (TypeError, ValueError):
            idx = -1
        LOGGER.info('TV SET_INPUT: raw command=%s extracted=%s idx=%d',
                    command, raw, idx)
        try:
            c = self._ensure_connected()
            if not self._input_list:
                r = c.get_input_list()
                self._input_list = r.get('devices') or []
            LOGGER.info('TV SET_INPUT: input list = %s',
                        ['%d:%s' % (i, x.get('id') or x.get('appId') or '?')
                         for i, x in enumerate(self._input_list)])
            if idx < 0 or idx >= len(self._input_list):
                LOGGER.warning('TV: no input at index %d', idx)
                return
            input_dev = self._input_list[idx]
            resp = c.set_input(input_dev['id'])
            LOGGER.info('TV SET_INPUT: switched to %s, TV responded %s',
                        input_dev['id'], resp)
            self.setDriver('GV2', idx)
            self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV SET_INPUT failed: %s', e)

    def cmd_ch_up(self, command=None):
        try:
            self._ensure_connected().channel_up()
        except Exception as e:
            LOGGER.warning('TV CH_UP: %s', e)

    def cmd_ch_down(self, command=None):
        try:
            self._ensure_connected().channel_down()
        except Exception as e:
            LOGGER.warning('TV CH_DOWN: %s', e)

    def cmd_media_play(self, command=None):
        try:
            self._ensure_connected().media_play()
        except Exception as e:
            LOGGER.warning('TV MEDIA_PLAY: %s', e)

    def cmd_media_pause(self, command=None):
        try:
            self._ensure_connected().media_pause()
        except Exception as e:
            LOGGER.warning('TV MEDIA_PAUSE: %s', e)

    def cmd_media_stop(self, command=None):
        try:
            self._ensure_connected().media_stop()
        except Exception as e:
            LOGGER.warning('TV MEDIA_STOP: %s', e)

    def cmd_launch_app(self, command):
        app_id = str(extract_value(command) or '').strip()
        if not app_id:
            return
        try:
            c = self._ensure_connected()
            c.launch_app(app_id)
            self.setDriver('GV3', APP_INDEX.get(app_id, 0))
            self.reportDrivers()
        except Exception as e:
            LOGGER.warning('TV LAUNCH_APP: %s', e)

    def cmd_query(self, command=None):
        self.refresh_status()

    def query(self, command=None):
        self.reportDrivers()

    commands = {
        'QUERY': cmd_query,
        'DON': cmd_don,
        'DOF': cmd_dof,
        'BRT': cmd_brt,
        'DIM': cmd_dim,
        'MUTE': cmd_mute,
        'SET_VOLUME': cmd_set_volume,
        'SET_INPUT': cmd_set_input,
        'CH_UP': cmd_ch_up,
        'CH_DOWN': cmd_ch_down,
        'LAUNCH_APP': cmd_launch_app,
        'MEDIA_PLAY': cmd_media_play,
        'MEDIA_PAUSE': cmd_media_pause,
        'MEDIA_STOP': cmd_media_stop,
    }
