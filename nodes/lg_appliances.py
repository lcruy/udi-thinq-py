"""Washer / Dryer / Dishwasher / Refrigerator / Air Purifier / Generic nodes."""

import logging

from .lg_appliance_base import LGApplianceBase, extract_value

LOGGER = logging.getLogger(__name__)

_ENERGY_DRIVERS = [
    {'driver': 'GV_KWH',      'value': 0, 'uom': 33},  # Energy today (kWh)
    {'driver': 'GV_KWH_YEST', 'value': 0, 'uom': 33},  # Energy yesterday
    {'driver': 'GV_KWH_MON',  'value': 0, 'uom': 33},  # Energy this month
    {'driver': 'GV_KWH_LMON', 'value': 0, 'uom': 33},  # Energy last month
]


class LGWasher(LGApplianceBase):
    id = 'LG_WASHER'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 2},   # Power
        {'driver': 'GV1', 'value': 0, 'uom': 25},  # Run state: 0=Idle 1=Running 2=Paused 3=Complete 4=Error
        {'driver': 'GV2', 'value': 0, 'uom': 45},  # Remaining minutes
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def update_from_status(self, s):
        # Washer status is an array; take the first MAIN location entry
        if isinstance(s, list):
            entry = next((e for e in s
                          if (e.get('location') or {}).get('locationName') == 'MAIN'),
                         s[0] if s else {})
        else:
            entry = s
        op = entry.get('operation') or {}
        run = entry.get('runState') or {}
        timer = entry.get('timer') or {}

        pw = (op.get('washerOperationMode') or '').upper()
        if pw:
            self.setDriver('ST', 0 if pw in ('POWER_OFF', 'STOP') else 100)

        st_map = {'POWER_OFF': 0, 'INITIAL': 0, 'SLEEP': 0, 'RUNNING': 1,
                  'DETECTING': 1, 'PAUSE': 2, 'END': 3, 'COMPLETE': 3, 'ERROR': 4}
        cur = run.get('currentState') or ''
        st = st_map.get(cur.upper())
        if st is not None:
            self.setDriver('GV1', st)
        if cur == 'POWER_OFF':
            self.setDriver('ST', 0)
        if cur and cur != 'POWER_OFF':
            self.setDriver('ST', 100)

        remain = (timer.get('remainHour') or 0) * 60 + (timer.get('remainMinute') or 0)
        self.setDriver('GV2', remain)

    def cmd_start(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'washerOperationMode': 'START'}})
        except Exception as e:
            LOGGER.warning('START: %s', e)

    def cmd_pause(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'washerOperationMode': 'PAUSE'}})
        except Exception as e:
            LOGGER.warning('PAUSE: %s', e)

    def cmd_stop(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'washerOperationMode': 'STOP'}})
        except Exception as e:
            LOGGER.warning('STOP: %s', e)

    commands = {
        'QUERY': LGApplianceBase.cmd_query,
        'DON': LGApplianceBase.cmd_don,
        'DOF': LGApplianceBase.cmd_dof,
        'START': cmd_start,
        'PAUSE': cmd_pause,
        'STOP': cmd_stop,
    }


class LGDryer(LGApplianceBase):
    id = 'LG_DRYER'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 2},
        {'driver': 'GV1', 'value': 0, 'uom': 25},
        {'driver': 'GV2', 'value': 0, 'uom': 45},
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def update_from_status(self, s):
        op = s.get('operation') or {}
        run = s.get('runState') or {}
        timer = s.get('timer') or {}

        pw = (op.get('dryerOperationMode') or '').upper()
        cur = run.get('currentState') or ''
        if cur:
            self.setDriver('ST', 0 if cur == 'POWER_OFF' else 100)
        elif pw:
            self.setDriver('ST', 0 if pw == 'POWER_OFF' else 100)

        st_map = {'POWER_OFF': 0, 'INITIAL': 0, 'SLEEP': 0, 'DETECTING': 1,
                  'RUNNING': 1, 'COOLING': 1, 'WRINKLE_CARE': 1, 'PAUSE': 2,
                  'END': 3, 'COMPLETE': 3, 'ERROR': 4, 'RESERVED': 5}
        st = st_map.get(cur.upper())
        if st is not None:
            self.setDriver('GV1', st)

        remain = (timer.get('remainHour') or 0) * 60 + (timer.get('remainMinute') or 0)
        self.setDriver('GV2', remain)


class LGDishwasher(LGApplianceBase):
    id = 'LG_DISHWASHER'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 2},
        {'driver': 'GV1', 'value': 0, 'uom': 25},
        {'driver': 'GV2', 'value': 0, 'uom': 45},
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def update_from_status(self, s):
        op = s.get('operation') or {}
        run = s.get('runState') or {}
        timer = s.get('timer') or {}

        pw = (op.get('dishWasherOperationMode') or '').upper()
        cur = run.get('currentState') or ''
        if cur:
            self.setDriver('ST', 0 if cur == 'POWER_OFF' else 100)
        elif pw:
            self.setDriver('ST', 0 if pw == 'POWER_OFF' else 100)

        st_map = {'POWER_OFF': 0, 'INITIAL': 0, 'PAUSE': 2, 'END': 3,
                  'CANCEL': 3, 'ERROR': 4, 'RINSING': 1, 'NIGHT_DRY': 1,
                  'RESERVED': 5}
        st = st_map.get(cur.upper())
        if st is not None:
            self.setDriver('GV1', st)

        remain = (timer.get('remainHour') or 0) * 60 + (timer.get('remainMinute') or 0)
        self.setDriver('GV2', remain)


class LGRefrigerator(LGApplianceBase):
    id = 'LG_FRIDGE'

    drivers = [
        {'driver': 'ST',  'value': 100, 'uom': 2},
        {'driver': 'GV1', 'value': 37,  'uom': 17},  # Fridge temp
        {'driver': 'GV2', 'value': 0,   'uom': 17},  # Freezer temp
        {'driver': 'GV3', 'value': 0,   'uom': 2},   # Door open
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0,   'uom': 2},
    ]

    def update_from_status(self, s):
        self.setDriver('ST', 100)

        # temperature is an array: [{ locationName: "FRIDGE",
        # targetTemperature, unit }, ...]
        temps = s.get('temperature')
        temps = temps if isinstance(temps, list) else []
        fridge = next((t for t in temps if t.get('locationName') == 'FRIDGE'), None)
        freezer = next((t for t in temps if t.get('locationName') == 'FREEZER'), None)
        if fridge and fridge.get('targetTemperature') is not None:
            self.setDriver('GV1', fridge['targetTemperature'])
        if freezer and freezer.get('targetTemperature') is not None:
            self.setDriver('GV2', freezer['targetTemperature'])

        # doorStatus is an array: [{ locationName: "MAIN", doorState: "OPEN"|"CLOSE" }]
        doors = s.get('doorStatus')
        doors = doors if isinstance(doors, list) else []
        any_open = any((d.get('doorState') or '').upper() == 'OPEN' for d in doors)
        self.setDriver('GV3', 1 if any_open else 0)

    def cmd_set_fridge_temp(self, command):
        raw = extract_value(command)
        LOGGER.info('SET_FRIDGE_TEMP: raw command = %s, extracted value = %s',
                    command, raw)
        try:
            t_f = int(float(raw))
        except (TypeError, ValueError):
            LOGGER.warning('SET_FRIDGE_TEMP: could not parse value from message')
            return
        t_c = round((t_f - 32) * 5.0 / 9.0)
        t_c = max(1, min(7, t_c))  # FRIDGE valid range per device profile: 1-7 C
        LOGGER.info('SET_FRIDGE_TEMP: %dF -> sending %dC', t_f, t_c)
        try:
            result = self.client.control_device(self.device_id, {
                'temperature': {'targetTemperature': t_c,
                                'locationName': 'FRIDGE', 'unit': 'C'}})
            LOGGER.info('SET_FRIDGE_TEMP: success — %s', result)
            self.setDriver('GV1', t_f)
        except Exception as e:
            LOGGER.warning('SET_FRIDGE_TEMP failed: %s', e)

    def cmd_set_freezer_temp(self, command):
        raw = extract_value(command)
        LOGGER.info('SET_FREEZER_TEMP: raw command = %s, extracted value = %s',
                    command, raw)
        try:
            t_f = int(float(raw))
        except (TypeError, ValueError):
            LOGGER.warning('SET_FREEZER_TEMP: could not parse value from message')
            return
        t_c = round((t_f - 32) * 5.0 / 9.0)
        t_c = max(-23, min(-15, t_c))  # FREEZER valid range: -23 to -15 C
        LOGGER.info('SET_FREEZER_TEMP: %dF -> sending %dC', t_f, t_c)
        try:
            result = self.client.control_device(self.device_id, {
                'temperature': {'targetTemperature': t_c,
                                'locationName': 'FREEZER', 'unit': 'C'}})
            LOGGER.info('SET_FREEZER_TEMP: success — %s', result)
            self.setDriver('GV2', t_f)
        except Exception as e:
            LOGGER.warning('SET_FREEZER_TEMP failed: %s', e)

    commands = {
        'QUERY': LGApplianceBase.cmd_query,
        'SET_FRIDGE_TEMP': cmd_set_fridge_temp,
        'SET_FREEZER_TEMP': cmd_set_freezer_temp,
    }


class LGAirPurifier(LGApplianceBase):
    id = 'LG_AIRPURIFIER'

    drivers = [
        {'driver': 'ST',  'value': 0, 'uom': 2},
        {'driver': 'GV1', 'value': 0, 'uom': 56},  # PM1
        {'driver': 'GV2', 'value': 0, 'uom': 56},  # PM2.5
        {'driver': 'GV3', 'value': 0, 'uom': 56},  # PM10
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def update_from_status(self, s):
        op = s.get('operation') or {}
        aq = s.get('airQualitySensor') or {}  # docs: airQualitySensor not airQuality

        pw = (op.get('airPurifierOperationMode') or '').upper()
        if pw:
            self.setDriver('ST', 100 if pw == 'POWER_ON' else 0)

        if aq.get('PM1') is not None:
            self.setDriver('GV1', aq['PM1'])
        if aq.get('PM2') is not None:
            self.setDriver('GV2', aq['PM2'])
        if aq.get('PM10') is not None:
            self.setDriver('GV3', aq['PM10'])


class LGGeneric(LGApplianceBase):
    id = 'LG_GENERIC'

    drivers = [
        {'driver': 'ST', 'value': 0, 'uom': 2},
    ] + _ENERGY_DRIVERS + [
        {'driver': 'ERR', 'value': 0, 'uom': 2},
    ]

    def update_from_status(self, s):
        # Cooktop returns an array per burner zone — use first entry
        entry = (s[0] if s else {}) if isinstance(s, list) else s
        op = entry.get('operation') or {}
        run = entry.get('runState') or {}

        # Try various power field names across device types
        pw_op = (op.get('operationMode') or op.get('powerState')
                 or op.get('hoodOperationMode') or '').upper()
        pw_run = (run.get('currentState') or '').upper()

        if pw_op:
            if pw_op in ('POWER_ON', 'ON'):
                self.setDriver('ST', 100)
            elif pw_op == 'POWER_OFF':
                self.setDriver('ST', 0)
        if pw_run:
            if pw_run in ('INITIAL', 'STANDBY', 'POWER_OFF'):
                self.setDriver('ST', 0)
            else:
                self.setDriver('ST', 100)
