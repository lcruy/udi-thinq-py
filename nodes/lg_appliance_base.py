"""
LGApplianceBase
Base class for all LG ThinQ appliance nodes.
Subclasses override:
  - drivers  (class attribute)
  - commands (class attribute)
  - update_from_status(status)
"""

import datetime
import logging
import re
import time

import udi_interface

LOGGER = logging.getLogger(__name__)


def extract_value(command):
    """Robustly extract a command's parameter value — PG3x/ISY may hand it
    back as command['value'], command['query']['value'], or
    command['query']['value.uomXX'] depending on the UOM-suffixed query
    string ISY actually sends."""
    if command is None:
        return None
    if command.get('value') is not None:
        return command['value']
    q = command.get('query') or command
    if isinstance(q, dict):
        if q.get('value') is not None:
            return q['value']
        for k, v in q.items():
            if k == 'value' or str(k).startswith('value.'):
                return v
    return None


class LGApplianceBase(udi_interface.Node):
    id = 'LG_GENERIC'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 2},
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def __init__(self, polyglot, primary, address, name):
        super().__init__(polyglot, primary, address, name)

        # Set by controller after construction
        self.device_id = None
        self.client = None
        self.on_energy_support_determined = None  # callable(device_id, bool)

        # Energy support — determined on first poll
        self._energy_supported = None    # None=unknown, True=yes, False=no
        self._last_energy_fetch = None   # timestamp of last energy fetch
        self._last_energy_date = None    # YYYYMMDD of last fetch — day rollover

    # Override in subclass to map API status -> drivers
    def update_from_status(self, status):
        pass

    # ── Energy ──────────────────────────────────────────────────────────────

    def fetch_energy_if_supported(self):
        if not self.client or not self.device_id:
            return

        # First time — check if device supports energy reporting
        if self._energy_supported is None:
            try:
                ep = self.client.get_energy_profile(self.device_id)
                code = ep.get('resultCode', '0000')
                self._energy_supported = (code == '0000')
                if self._energy_supported:
                    LOGGER.info('%s: energy reporting supported', self.address)
                else:
                    LOGGER.info('%s: energy not supported (code %s)', self.address, code)
                if callable(self.on_energy_support_determined):
                    self.on_energy_support_determined(self.device_id, self._energy_supported)
            except Exception as e:
                # Distinguish a permanent "this product has no energy reporting"
                # answer from a genuinely transient failure. LG returns HTTP 406
                # with code 1221 "Not supported product" for devices (e.g. ACs)
                # that don't expose energy — that's a capability statement, not
                # a blip, so cache it as unsupported to stop polling every cycle.
                msg = str(e)
                permanently_unsupported = (
                    re.search(r'HTTP 406\b', msg)
                    or re.search(r'"code"\s*:\s*"1221"', msg)
                    or re.search(r'Not supported product', msg, re.I)
                )
                if permanently_unsupported:
                    self._energy_supported = False
                    LOGGER.info('%s: energy not supported (device has no energy '
                                'profile) — will not retry', self.address)
                    if callable(self.on_energy_support_determined):
                        self.on_energy_support_determined(self.device_id, False)
                    return
                # Genuinely transient (network blip, rate limit, 5xx) — leave
                # _energy_supported as None so we retry on the next poll.
                LOGGER.warning('%s: energy profile check failed (will retry) — %s',
                               self.address, msg)
                return

        if not self._energy_supported:
            return

        # Throttle to once per hour, but always re-fetch on day rollover
        now = datetime.datetime.utcnow()
        today = now.strftime('%Y%m%d')
        day_rollover = self._last_energy_date and self._last_energy_date != today
        hour_elapsed = (not self._last_energy_fetch
                        or (time.time() - self._last_energy_fetch) >= 3600)
        if not hour_elapsed and not day_rollover:
            return

        self._last_energy_fetch = time.time()
        self._last_energy_date = today

        # ── Today + Yesterday (single range query) ───────────────────────────
        # LG's API rejects startDate=endDate=today with "Unacceptable
        # parameters" — today's data isn't finalized yet. Query a 2-day range
        # instead and pick out each day's entry from the returned dataList.
        try:
            yesterday = (now - datetime.timedelta(days=1)).strftime('%Y%m%d')
            eu_range = self.client.get_energy_usage(self.device_id, 'DAILY',
                                                    yesterday, today)
            if eu_range.get('resultCode') == '0000':
                data_list = (eu_range.get('result') or {}).get('dataList') or []
                today_entry = next((d for d in data_list if d.get('usedDate') == today), None)
                yest_entry = next((d for d in data_list if d.get('usedDate') == yesterday), None)
                if today_entry and today_entry.get('energyUsage') is not None:
                    kwh = today_entry['energyUsage'] / 1000.0
                    self.setDriver('GV_KWH', round(kwh, 3))
                    LOGGER.debug('%s: energy today = %.3f kWh', self.address, kwh)
                if yest_entry and yest_entry.get('energyUsage') is not None:
                    kwh = yest_entry['energyUsage'] / 1000.0
                    self.setDriver('GV_KWH_YEST', round(kwh, 3))
                    LOGGER.debug('%s: energy yesterday = %.3f kWh', self.address, kwh)
        except Exception as e:
            LOGGER.debug('%s: energy today/yesterday fetch failed — %s', self.address, e)

        # ── This month ───────────────────────────────────────────────────────
        try:
            this_month = today[:6]
            eu_mon = self.client.get_energy_usage(self.device_id, 'MONTHLY',
                                                  this_month, this_month)
            if eu_mon.get('resultCode') == '0000':
                kwh = self._extract_kwh(eu_mon.get('result') or {})
                if kwh is not None:
                    self.setDriver('GV_KWH_MON', round(kwh, 3))
                    LOGGER.debug('%s: energy this month = %.3f kWh', self.address, kwh)
        except Exception as e:
            LOGGER.debug('%s: energy this-month fetch failed — %s', self.address, e)

        # ── Last month ───────────────────────────────────────────────────────
        try:
            first_of_month = now.replace(day=1)
            last_month = (first_of_month - datetime.timedelta(days=1)).strftime('%Y%m')
            eu_lmon = self.client.get_energy_usage(self.device_id, 'MONTHLY',
                                                   last_month, last_month)
            if eu_lmon.get('resultCode') == '0000':
                kwh = self._extract_kwh(eu_lmon.get('result') or {})
                if kwh is not None:
                    self.setDriver('GV_KWH_LMON', round(kwh, 3))
                    LOGGER.debug('%s: energy last month = %.3f kWh', self.address, kwh)
        except Exception as e:
            LOGGER.debug('%s: energy last-month fetch failed — %s', self.address, e)

    def _extract_kwh(self, result):
        """LG API returns: { dataList: [{ usedDate: "YYYYMMDD", energyUsage:
        <Wh> }], property: ["energyUsage"] }. energyUsage is Wh -> kWh."""
        data_list = result.get('dataList') if isinstance(result, dict) else None
        if isinstance(data_list, list) and data_list:
            last = data_list[-1]
            if last.get('energyUsage') is not None:
                return float(last['energyUsage']) / 1000.0

        # Fallback: scan for any numeric energy-related field
        records = result if isinstance(result, list) else [result]
        last = records[-1] if records else {}
        if isinstance(last, dict):
            for k, v in last.items():
                if isinstance(v, (int, float)) and (
                        'energy' in k.lower() or 'kwh' in k.lower()):
                    return v / 1000.0 if v > 100 else float(v)  # assume Wh if > 100

            if last:
                LOGGER.info('%s: unknown energy result shape — %s', self.address, result)
        return None

    # ── Standard commands ─────────────────────────────────────────────────────

    def cmd_query(self, command=None):
        if not self.client or not self.device_id:
            return
        try:
            s = self.client.get_device_status(self.device_id)
            self.update_from_status(s)
            self.fetch_energy_if_supported()
        except Exception as e:
            LOGGER.warning('QUERY failed for %s: %s', self.address, e)

    def cmd_don(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'powerState': 'POWER_ON'}})
            self.setDriver('ST', 100)
        except Exception as e:
            LOGGER.warning('DON failed for %s: %s', self.address, e)

    def cmd_dof(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'powerState': 'POWER_OFF'}})
            self.setDriver('ST', 0)
        except Exception as e:
            LOGGER.warning('DOF failed for %s: %s', self.address, e)

    def query(self, command=None):
        self.reportDrivers()

    commands = {
        'QUERY': cmd_query,
        'DON': cmd_don,
        'DOF': cmd_dof,
    }
