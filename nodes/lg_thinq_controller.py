import json
import logging
import os
import re

import udi_interface

from lib.lg_thinq_client import LGThinQClient
from .lg_air_conditioner import LGAirConditioner, LGAirConditionerCoolOnly
from .lg_appliances import (LGAirPurifier, LGDishwasher, LGDryer, LGGeneric,
                            LGRefrigerator, LGWasher)
from .lg_tv_node import LGTVNode

LOGGER = logging.getLogger(__name__)

DEVICE_TYPE_MAP = {
    # PAT API (smartsolution) format — DEVICE_ prefix stripped in discover()
    'AIR_CONDITIONER':     'LG_AC',
    'WASHER':              'LG_WASHER',
    'WASHTOWER_WASHER':    'LG_WASHER',
    'DRYER':               'LG_DRYER',
    'WASHTOWER_DRYER':     'LG_DRYER',
    'REFRIGERATOR':        'LG_FRIDGE',
    'KIMCHI_REFRIGERATOR': 'LG_FRIDGE',
    'WINE_CELLAR':         'LG_FRIDGE',
    'DISH_WASHER':         'LG_DISHWASHER',
    'AIR_PURIFIER':        'LG_AIRPURIFIER',
    'AIR_PURIFIER_FAN':    'LG_AIRPURIFIER',
    'TELEVISION':          'LG_TV',
    'TV':                  'LG_TV',
    'MICROWAVE_OVEN':      'LG_GENERIC',
    'OVEN':                'LG_GENERIC',
    'COOKTOP':             'LG_GENERIC',
    'STYLER':              'LG_GENERIC',
    'DEHUMIDIFIER':        'LG_GENERIC',
    'ROBOT_CLEANER':       'LG_GENERIC',
    'WATER_HEATER':        'LG_GENERIC',
}

CLASS_MAP = {
    'LG_AC':           LGAirConditioner,
    'LG_AC_COOLONLY':  LGAirConditionerCoolOnly,
    'LG_WASHER':       LGWasher,
    'LG_DRYER':        LGDryer,
    'LG_FRIDGE':       LGRefrigerator,
    'LG_DISHWASHER':   LGDishwasher,
    'LG_AIRPURIFIER':  LGAirPurifier,
    'LG_TV':           LGTVNode,
    'LG_GENERIC':      LGGeneric,
}

_BASE_DIR = os.path.join(os.path.expanduser('~'), '.pg3', 'ns', 'lg-thinq')
KEY_DIR = os.path.join(_BASE_DIR, 'keys')
CACHE_FILE = os.path.join(_BASE_DIR, 'energy-cache.json')
AC_CACHE_FILE = os.path.join(_BASE_DIR, 'ac-caps-cache.json')
# bump to invalidate old cache (v1 could wrongly cache false on transient errors)
ENERGY_CACHE_VERSION = 2


def load_energy_cache():
    try:
        with open(CACHE_FILE, 'r') as f:
            data = json.load(f)
        if data.get('__version') != ENERGY_CACHE_VERSION:
            return {'__version': ENERGY_CACHE_VERSION}
        return data
    except Exception:
        return {'__version': ENERGY_CACHE_VERSION}


def save_energy_cache(cache):
    try:
        cache['__version'] = ENERGY_CACHE_VERSION
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, 'w') as f:
            json.dump(cache, f, indent=2)
    except Exception:
        pass  # non-fatal


def load_ac_caps_cache():
    try:
        with open(AC_CACHE_FILE, 'r') as f:
            return json.load(f)
    except Exception:
        return {}


def save_ac_caps_cache(cache):
    try:
        os.makedirs(os.path.dirname(AC_CACHE_FILE), exist_ok=True)
        with open(AC_CACHE_FILE, 'w') as f:
            json.dump(cache, f, indent=2)
    except Exception:
        pass  # non-fatal


class LGThinQController(udi_interface.Node):
    id = 'LG_THINQ_CTL'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 56},
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def __init__(self, polyglot, primary, address, name):
        super().__init__(polyglot, primary, address, name)
        self.poly = polyglot

        self.client = None
        self._tv_params = {}
        self._params_processing = False

        # MQTT push (embedded AWS IoT Core). None until set up; when connected,
        # polling of appliance status is suppressed in favor of events.
        self.events = None
        self._push_enabled = True       # overridable via enablePush custom param
        self._broker_cfg = None         # future external-broker republish config
        self._appliance_device_ids = []  # deviceIds eligible for event subscription

        # Subscribe to Polyglot lifecycle events
        polyglot.subscribe(polyglot.CUSTOMPARAMS, self.on_custom_params)
        polyglot.subscribe(polyglot.POLL, self.on_poll)
        polyglot.subscribe(polyglot.STOP, self.on_stop)

        polyglot.ready()
        polyglot.addNode(self)

    # ── Custom parameters ─────────────────────────────────────────────────────

    def on_custom_params(self, params):
        LOGGER.info('LGThinQController: processing custom params')
        params = dict(params or {})

        # Deduplicate — if we're already processing params, skip
        if self._params_processing:
            LOGGER.debug('on_custom_params: already processing, skipping duplicate call')
            return
        self._params_processing = True
        try:
            self._process_params(params)
        finally:
            self._params_processing = False

    def _process_params(self, params):
        # ── Parse TV configuration ────────────────────────────────────────────
        # Format 1 (preferred): LG_TV_1_IP, LG_TV_1_MAC, LG_TV_1_NAME (numbered)
        # Format 2 (legacy):    tv_<id>_ip, tv_<id>_mac
        # Both formats can coexist.
        self._tv_params = {}

        # Format 1: LG_TV_N_IP / LG_TV_N_MAC / LG_TV_N_NAME / LG_TV_N_BROADCAST
        numbered = {}
        for k, v in params.items():
            m = re.match(r'^LG_TV_(\d+)_(IP|MAC|NAME|BROADCAST)$', k, re.I)
            if m:
                num, field = m.group(1), m.group(2).lower()
                numbered.setdefault(num, {})[field] = (v or '').strip()
        for num, entry in numbered.items():
            if not entry.get('ip'):
                LOGGER.warning('LG_TV_%s_IP is missing, skipping TV #%s', num, num)
                continue
            if entry.get('name'):
                tv_id = re.sub(r'[^a-z0-9]', '', entry['name'].lower())[:16]
            else:
                tv_id = 'tv' + num
            self._tv_params[tv_id] = {
                'ip': entry['ip'],
                'mac': entry.get('mac') or None,
                'name': entry.get('name') or ('LG TV ' + num),
                'broadcast': entry.get('broadcast') or None,
            }

        # Format 2: tv_<id>_ip / tv_<id>_mac (legacy, still supported)
        for k, v in params.items():
            m = re.match(r'^tv_([a-zA-Z0-9]+)_(ip|mac)$', k, re.I)
            if m:
                dev_id, field = m.group(1), m.group(2).lower()
                entry = self._tv_params.setdefault(dev_id, {})
                if not entry.get(field):  # don't overwrite numbered format
                    entry[field] = (v or '').strip()

        pat = (params.get('accessToken') or '').strip()
        client_id = (params.get('clientId') or '').strip()
        country_code = (params.get('countryCode') or 'US').strip().upper()
        # pollInterval is configured in the PG3 UI (short poll setting)

        # ── Push (MQTT) options ──────────────────────────────────────────────
        # enablePush: "true"/"false" (default true). When push connects,
        # appliance status is event-driven and the short poll stops hammering
        # the cloud.
        ep = str(params.get('enablePush') or 'true').strip().lower()
        self._push_enabled = ep not in ('false', '0', 'no')
        # Future external broker (inert unless a URL is supplied):
        #   mqttBrokerUrl=mqtt://10.0.0.5:1883  mqttBrokerUser=... mqttBrokerPass=...
        broker_url = (params.get('mqttBrokerUrl') or '').strip()
        self._broker_cfg = {
            'url': broker_url,
            'user': (params.get('mqttBrokerUser') or '').strip(),
            'pass': (params.get('mqttBrokerPass') or '').strip(),
        } if broker_url else None

        if not pat or not client_id:
            LOGGER.warning('LG ThinQ: accessToken and clientId are required '
                           'in Custom Parameters')
            self.poly.Notices['cfg'] = ('Please set accessToken and clientId '
                                        'in Custom Parameters')
            self.setDriver('ERR', 1)
            return
        self.poly.Notices.delete('cfg')

        self.client = LGThinQClient(pat, client_id, country_code)

        valid = self.client.validate_credentials()
        if not valid['ok']:
            LOGGER.error('LG ThinQ credentials invalid: %s', valid['error'])
            self.setDriver('ERR', 1)
            return

        LOGGER.info('LG ThinQ credentials OK')
        self.setDriver('ERR', 0)

        self.discover()
        LOGGER.info('Discovery complete — invoking push setup')
        self._setup_push()

    # ── Push setup / teardown ─────────────────────────────────────────────────

    def _setup_push(self):
        LOGGER.info('_setup_push: entered (pushEnabled=%s, hasClient=%s)',
                    self._push_enabled, bool(self.client))
        if not self._push_enabled:
            LOGGER.info('Push disabled by config (enablePush=false) — using polling')
            return
        if not self.client:
            LOGGER.warning('_setup_push: no client available — cannot start push')
            return
        if self.events and self.events.connected:
            LOGGER.info('_setup_push: push already connected')
            return

        LOGGER.info('_setup_push: starting push bootstrap (%d appliance device(s))',
                    len(self._appliance_device_ids))
        from lib.lg_thinq_events import LGThinQEvents
        self.events = LGThinQEvents(
            client=self.client,
            client_id=self.client.client_id,
            key_dir=KEY_DIR,
            logger=LOGGER,
            broker=self._broker_cfg,
            on_event=self._on_push_event,
            on_push=lambda device_id, push: LOGGER.info(
                'Push notification for %s: %s', device_id,
                push.get('pushType') or push),
        )

        ok = self.events.setup()
        if not ok:
            LOGGER.info('Push unavailable — continuing with polling')
            return

        for dev_id in self._appliance_device_ids:
            self.events.subscribe_device(dev_id)
        LOGGER.info('Push active for %d appliance(s); appliance polling suppressed',
                    len(self._appliance_device_ids))

    def _on_push_event(self, device_id, report):
        """Map an incoming event delta to its node and merge it (drivers are
        guarded, so a partial report never clobbers untouched values)."""
        node = self._node_by_device_id(device_id)
        if not node or not hasattr(node, 'update_from_status'):
            return
        try:
            node.update_from_status(report)
            node.reportDrivers()
        except Exception as e:
            LOGGER.debug('Push event apply failed for %s: %s', device_id, e)

    def _node_by_device_id(self, device_id):
        for node in self.poly.getNodes().values():
            if getattr(node, 'device_id', None) == device_id:
                return node
        return None

    # ── Polling ───────────────────────────────────────────────────────────────

    def on_poll(self, poll_flag):
        if 'longPoll' in poll_flag:
            self.on_long_poll()
        else:
            self.on_short_poll()

    def on_short_poll(self):
        LOGGER.info('Short poll fired — refreshing all device statuses')
        self._refresh_all_statuses()
        LOGGER.info('Short poll complete')

    def on_long_poll(self):
        if not self.client:
            LOGGER.warning('Long poll: no client, skipping')
            return
        LOGGER.info('Long poll: re-running discovery')
        self.discover()  # refreshes _appliance_device_ids (may add new nodes)
        # Keep event subscriptions alive (they expire) and recover MQTT if dropped.
        if self._push_enabled:
            if self.events and self.events.connected:
                self.events.renew(self._appliance_device_ids)
            else:
                LOGGER.info('Long poll: push not connected, attempting (re)setup')
                self._setup_push()

    def on_stop(self):
        LOGGER.info('LG ThinQ node server stopping')
        if self.events:
            try:
                self.events.disconnect()
            except Exception:
                pass
        # Disconnect any TV WebSocket connections
        for node in self.poly.getNodes().values():
            if hasattr(node, 'disconnect') and callable(node.disconnect):
                try:
                    node.disconnect()
                except Exception:
                    pass
        self.poly.stop()

    # ── Discovery ─────────────────────────────────────────────────────────────

    def discover(self):
        if not self.client:
            LOGGER.warning('discover() called but no client — configure '
                           'Custom Parameters first')
            return

        LOGGER.info('Discovering LG ThinQ devices...')
        try:
            devices = self.client.get_device_list()
        except Exception as e:
            LOGGER.error('Device list failed: %s', e)
            self.setDriver('ERR', 1)
            return

        LOGGER.info('Found %d device(s)', len(devices))
        energy_cache = load_energy_cache()
        ac_caps_cache = load_ac_caps_cache()
        self._appliance_device_ids = []

        for device in devices:
            device_id = device.get('deviceId')
            address = self._make_address(device_id)
            info = device.get('deviceInfo') or device
            name = (info.get('alias') or info.get('deviceType') or device_id)[:14]
            dev_type = (info.get('deviceType') or 'UNKNOWN').upper().replace('DEVICE_', '')
            def_id = DEVICE_TYPE_MAP.get(dev_type, 'LG_GENERIC')

            # TVs from the ThinQ API are not controllable via cloud — skip and
            # let _tv_params discovery below add them via local WebSocket.
            if def_id == 'LG_TV':
                LOGGER.debug('Skipping ThinQ cloud TV entry for %s — will add '
                             'via local IP if configured', name)
                continue

            # Cloud appliances that are reportable are eligible for MQTT
            # events. Non-reportable ones still get a node, kept fresh by polls.
            if info.get('reportable') is not False:
                self._appliance_device_ids.append(device_id)

            existing = self.poly.getNode(address)

            # For AC units not yet added, check heat capability once so we can
            # pick the correct nodeDef (LG_AC vs LG_AC_COOLONLY) — ISY can't
            # hide commands/drivers per-instance, only per-nodeDef.
            if def_id == 'LG_AC' and not existing:
                if device_id in ac_caps_cache:
                    def_id = 'LG_AC' if ac_caps_cache[device_id] else 'LG_AC_COOLONLY'
                else:
                    try:
                        profile = self.client.get_device_profile(device_id)
                        job_mode = ((profile.get('property') or {})
                                    .get('airConJobMode') or {}).get('currentJobMode') or {}
                        writable = (job_mode.get('value') or {}).get('w') or []
                        has_heat = 'HEAT' in [str(m).upper() for m in writable]
                        ac_caps_cache[device_id] = has_heat
                        save_ac_caps_cache(ac_caps_cache)
                        def_id = 'LG_AC' if has_heat else 'LG_AC_COOLONLY'
                        LOGGER.info('%s: AC capability pre-check — hasHeat=%s',
                                    name, has_heat)
                    except Exception as e:
                        LOGGER.debug('%s: AC capability pre-check failed, '
                                     'defaulting to LG_AC — %s', name, e)

            if existing:
                LOGGER.debug('Node %s already exists, skipping add — wiring client',
                             address)
                existing.device_id = device_id
                existing.client = self.client
                # Restore cached energy support flag to avoid redundant API calls
                if device_id in energy_cache:
                    existing._energy_supported = energy_cache[device_id]
                # Fetch initial status for existing nodes too
                try:
                    status = self.client.get_device_status(device_id)
                    existing.update_from_status(status)
                except Exception as e:
                    LOGGER.warning('Initial status failed for %s: %s', device_id, e)
                continue

            LOGGER.info('Adding: "%s" type=%s nodeDefId=%s addr=%s',
                        name, dev_type, def_id, address)
            self._add_device_node(device, address, name, def_id, energy_cache)

        # ── Discover TVs from Custom Parameters ──────────────────────────────
        # TVs use local WebSocket (SSAP), not the ThinQ cloud API.
        for tv_id, tv_entry in self._tv_params.items():
            if not tv_entry.get('ip'):
                LOGGER.warning('TV "%s": tv_%s_ip is missing, skipping', tv_id, tv_id)
                continue

            address = self._make_address(tv_id, padded=False)
            existing = self.poly.getNode(address)
            if existing:
                LOGGER.debug('TV node %s already exists, skipping add — '
                             'refreshing status', address)
                try:
                    existing.refresh_status()
                except Exception:
                    pass
                continue

            name = (tv_entry.get('name') or ('LG TV ' + tv_id))[:14]
            mac_addr = tv_entry.get('mac') or None

            LOGGER.info('Adding TV: "%s" ip=%s%s addr=%s', name, tv_entry['ip'],
                        (' mac=' + mac_addr) if mac_addr else '', address)

            node = LGTVNode(self.poly, self.address, address, name,
                            device_id=tv_id, tv_ip=tv_entry['ip'],
                            mac_addr=mac_addr, key_dir=KEY_DIR,
                            broadcast_addr=tv_entry.get('broadcast') or None)
            # NOTE: do NOT refresh_status() before addNode — the node doesn't
            # exist in IoX yet and setDriver calls would fail.
            try:
                self.poly.addNode(node)
                LOGGER.info('TV node added: %s', address)
                # Now safe to refresh status — node exists in IoX
                try:
                    node.refresh_status()
                except Exception:
                    pass
            except Exception as e:
                LOGGER.error('addNode failed for TV %s: %s', address, e)

        total_nodes = len(devices) + len(self._tv_params)
        self.setDriver('ST', total_nodes)
        self.setDriver('ERR', 0)

    def _add_device_node(self, device, address, name, def_id, energy_cache=None):
        energy_cache = energy_cache or {}
        device_id = device.get('deviceId')
        node_class = CLASS_MAP.get(def_id, LGGeneric)

        if def_id == 'LG_TV':
            tv_entry = self._tv_params.get(device_id, {})
            tv_ip = tv_entry.get('ip') or None
            mac_addr = tv_entry.get('mac') or None
            if not tv_ip:
                LOGGER.warning('TV "%s" (%s): no IP set. Add tv_%s_ip to '
                               'Custom Parameters', name, device_id, device_id)
            node = LGTVNode(self.poly, self.address, address, name,
                            device_id=device_id, tv_ip=tv_ip,
                            mac_addr=mac_addr, key_dir=KEY_DIR)
        else:
            node = node_class(self.poly, self.address, address, name)
            node.device_id = device_id
            node.client = self.client

            # Restore cached energy support flag
            if device_id in energy_cache:
                node._energy_supported = energy_cache[device_id]

            # Callback to persist energy support result when first determined
            def _persist_energy(dev_id, supported):
                cache = load_energy_cache()
                cache[dev_id] = supported
                save_energy_cache(cache)
            node.on_energy_support_determined = _persist_energy
            # NOTE: initial status is fetched AFTER addNode succeeds (below) —
            # calling setDriver before the node exists in IoX causes
            # "driver ... does not exist" errors.

        try:
            self.poly.addNode(node)
            LOGGER.info('Node added: %s', address)
            if def_id != 'LG_TV':
                # Now safe to fetch and apply initial status — node exists in IoX
                try:
                    status = self.client.get_device_status(device_id)
                    node.update_from_status(status)
                except Exception as e:
                    LOGGER.warning('Initial status failed for %s: %s', device_id, e)
        except Exception as e:
            LOGGER.error('addNode failed for %s: %s', address, e)

    # ── Polling ───────────────────────────────────────────────────────────────

    def _refresh_all_statuses(self):
        if not self.client:
            LOGGER.warning('_refresh_all_statuses: no client, skipping')
            return
        push_live = bool(self.events and self.events.connected)
        nodes = self.poly.getNodes()
        total = max(0, len(nodes) - 1)  # exclude controller
        LOGGER.info('_refresh_all_statuses: processing %d node(s)%s', total,
                    ' (push live — appliance status via events)' if push_live else '')
        for addr, node in nodes.items():
            if addr == self.address:
                continue
            has_refresh = hasattr(node, 'refresh_status')
            device_id = getattr(node, 'device_id', None)
            has_client = getattr(node, 'client', None) is not None
            try:
                if has_refresh and not device_id:
                    # TV node — local WebSocket, no cloud push, always poll
                    node.refresh_status()
                elif device_id and has_client:
                    # Appliance node — uses ThinQ cloud API.
                    # When push is live AND this device has an event
                    # subscription, status arrives via events; skip the status
                    # GET. Non-reportable appliances (not subscribed) are still
                    # polled. Energy is never pushed, so the throttled
                    # (~hourly) energy fetch always runs.
                    subscribed = push_live and device_id in self._appliance_device_ids
                    if not subscribed:
                        status = self.client.get_device_status(device_id)
                        node.update_from_status(status)
                    if (hasattr(node, 'fetch_energy_if_supported')
                            and getattr(node, '_energy_supported', None) is not False):
                        node.fetch_energy_if_supported()
                # else: node not ready yet
            except Exception as e:
                LOGGER.warning('Status refresh failed for %s: %s', addr, e)

    # ── Commands ──────────────────────────────────────────────────────────────

    def cmd_query(self, command=None):
        self._refresh_all_statuses()
        self.reportDrivers()

    def cmd_discover(self, command=None):
        self.discover()

    def query(self, command=None):
        self.reportDrivers()

    commands = {
        'QUERY': cmd_query,
        'DISCOVER': cmd_discover,
    }

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _make_address(device_id, padded=True):
        clean = re.sub(r'[^a-zA-Z0-9]', '', str(device_id)).lower()
        if padded:
            return clean[-14:].rjust(14, '0')
        return clean[:14]
