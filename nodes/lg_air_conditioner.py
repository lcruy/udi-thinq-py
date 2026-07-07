import logging

from .lg_appliance_base import LGApplianceBase, extract_value

LOGGER = logging.getLogger(__name__)


def _c_to_f(c):
    return round((c * 9.0 / 5.0 + 32.0) * 10) / 10.0


class LGAirConditioner(LGApplianceBase):
    id = 'LG_AC'

    drivers = [
        {'driver': 'ST',      'value': 0,  'uom': 2},   # Power on/off
        {'driver': 'CLITEMP', 'value': 0,  'uom': 17},  # Current temp F
        {'driver': 'CLISPC',  'value': 70, 'uom': 17},  # Cool setpoint
        {'driver': 'CLISPH',  'value': 70, 'uom': 17},  # Heat setpoint
        {'driver': 'GV1',     'value': 3,  'uom': 25},  # Mode: 0=Cool 1=Heat 2=Fan 3=Auto 4=Dry
        {'driver': 'GV2',     'value': 0,  'uom': 25},  # Fan: 0=Auto 1=Low 2=Mid 3=High 4=Turbo
        {'driver': 'GV_KWH',      'value': 0, 'uom': 33},  # Energy today (kWh)
        {'driver': 'GV_KWH_YEST', 'value': 0, 'uom': 33},  # Energy yesterday
        {'driver': 'GV_KWH_MON',  'value': 0, 'uom': 33},  # Energy this month
        {'driver': 'GV_KWH_LMON', 'value': 0, 'uom': 33},  # Energy last month
        {'driver': 'ERR',     'value': 0,  'uom': 2},
    ]

    _is_cool_only = False

    def __init__(self, polyglot, primary, address, name):
        super().__init__(polyglot, primary, address, name)
        # Determined from device profile on first poll — None = not yet
        # checked. For LG_AC_COOLONLY we already know the answer (False).
        self._has_heat = False if self._is_cool_only else None
        self._logged_temp_shape = False

    # ── Capability detection ──────────────────────────────────────────────────

    def _check_capabilities_if_needed(self):
        if self._has_heat is not None or not self.client or not self.device_id:
            return
        try:
            profile = self.client.get_device_profile(self.device_id)
            job_mode = ((profile.get('property') or {})
                        .get('airConJobMode') or {}).get('currentJobMode') or {}
            writable = (job_mode.get('value') or {}).get('w') or []
            self._has_heat = 'HEAT' in [str(m).upper() for m in writable]
            LOGGER.info('%s: AC capability check — hasHeat=%s (modes: %s)',
                        self.address, self._has_heat, ','.join(map(str, writable)))
        except Exception as e:
            LOGGER.debug('%s: AC capability check failed — %s (assuming cool+heat)',
                         self.address, e)
            self._has_heat = True  # safe default — don't block heat commands

    def update_from_status(self, s):
        try:
            self._check_capabilities_if_needed()
        except Exception:
            pass

        op = s.get('operation') or {}
        mode = s.get('airConJobMode') or {}
        temp = s.get('temperature') or {}
        flow = s.get('airFlow') or {}

        # Power: operation.airConOperationMode = "POWER_ON"|"POWER_OFF",
        # or runState.currentState
        pw = (op.get('airConOperationMode') or '').upper()
        run_st = ((s.get('runState') or {}).get('currentState') or '').upper()
        if pw:
            self.setDriver('ST', 100 if pw == 'POWER_ON' else 0)
        elif run_st:
            self.setDriver('ST', 0 if run_st in ('POWER_OFF', 'INITIAL') else 100)

        # ── Temperature handling ──────────────────────────────────────────────
        # The API may report values in C or F depending on device/account
        # region. temperatureInUnits, when present, gives an array of entries
        # each tagged with its own "unit" — find the F entry directly rather
        # than assuming index 0 is F (it's actually C first, F second).
        units_arr = s.get('temperatureInUnits')
        units_arr = units_arr if isinstance(units_arr, list) else []
        units_f = next((u for u in units_arr
                        if (u.get('unit') or '').upper() == 'F'), None)

        if not self._logged_temp_shape:
            LOGGER.info('%s: AC raw temp data — temperature=%s, temperatureInUnits=%s',
                        self.address, temp, s.get('temperatureInUnits'))
            self._logged_temp_shape = True

        temp_unit = (temp.get('unit') or '').upper()

        def convert(v):
            return v if temp_unit == 'F' else _c_to_f(v)

        # Current temperature — prefer the pre-converted F entry
        if units_f and units_f.get('currentTemperature') is not None:
            self.setDriver('CLITEMP', units_f['currentTemperature'])
        elif temp.get('currentTemperature') is not None:
            self.setDriver('CLITEMP', convert(temp['currentTemperature']))

        # Target temp (cool) — prefer pre-converted F entry's targetTemperature
        if units_f and units_f.get('targetTemperature') is not None:
            self.setDriver('CLISPC', units_f['targetTemperature'])
        else:
            raw_target = temp.get('coolTargetTemperature')
            if raw_target is None:
                raw_target = temp.get('autoTargetTemperature')
            if raw_target is None:
                raw_target = temp.get('targetTemperature')
            if raw_target is not None:
                self.setDriver('CLISPC', convert(raw_target))

        # Heat setpoint — only relevant on units that support heating
        if self._has_heat:
            if units_f and units_f.get('heatTargetTemperature') is not None:
                self.setDriver('CLISPH', units_f['heatTargetTemperature'])
            elif temp.get('heatTargetTemperature') is not None:
                self.setDriver('CLISPH', convert(temp['heatTargetTemperature']))

        # Mode: airConJobMode.currentJobMode
        mode_map = {'COOL': 0, 'HEAT': 1, 'FAN': 2, 'AUTO': 3, 'AIR_DRY': 4,
                    'AIRDRY': 4, 'AIR_CLEAN': 5, 'ENERGY_SAVING': 6}
        mode_val = mode_map.get((mode.get('currentJobMode') or '').upper())
        if mode_val is not None:
            self.setDriver('GV1', mode_val)

        # Fan speed: airFlow.windStrength
        speed_map = {'SLOW': 0, 'AUTO': 0, 'LOW': 1, 'MID': 2, 'HIGH': 3,
                     'POWER': 4, 'TURBO': 4}
        speed_val = speed_map.get((flow.get('windStrength') or '').upper())
        if speed_val is not None:
            self.setDriver('GV2', speed_val)

    # ── Commands ────────────────────────────────────────────────────────────

    def cmd_don(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'airConOperationMode': 'POWER_ON'}})
            self.setDriver('ST', 100)
        except Exception as e:
            LOGGER.warning('DON failed for %s: %s', self.address, e)

    def cmd_dof(self, command=None):
        try:
            self.client.control_device(self.device_id,
                                       {'operation': {'airConOperationMode': 'POWER_OFF'}})
            self.setDriver('ST', 0)
        except Exception as e:
            LOGGER.warning('DOF failed for %s: %s', self.address, e)

    def cmd_set_temp_cool(self, command):
        try:
            t_f = float(extract_value(command))
        except (TypeError, ValueError):
            return
        t_c = round((t_f - 32) * 5.0 / 9.0)
        try:
            self.client.control_device(self.device_id, {
                'temperature': {'coolTargetTemperature': t_c, 'unit': 'C'}})
            self.setDriver('CLISPC', t_f)
        except Exception as e:
            LOGGER.warning('SET_TEMP_COOL failed: %s', e)

    def cmd_set_temp_heat(self, command):
        if self._has_heat is False:
            LOGGER.warning('%s: SET_TEMP_HEAT ignored — this unit does not '
                           'support heating', self.address)
            return
        try:
            t_f = float(extract_value(command))
        except (TypeError, ValueError):
            return
        t_c = round((t_f - 32) * 5.0 / 9.0)
        try:
            self.client.control_device(self.device_id, {
                'temperature': {'heatTargetTemperature': t_c, 'unit': 'C'}})
            self.setDriver('CLISPH', t_f)
        except Exception as e:
            LOGGER.warning('SET_TEMP_HEAT failed: %s', e)

    def cmd_set_mode(self, command):
        val = extract_value(command)
        modes = ['COOL', 'HEAT', 'FAN', 'AUTO', 'AIR_DRY']
        try:
            mode = modes[int(val)]
        except (TypeError, ValueError, IndexError):
            return
        if mode == 'HEAT' and self._has_heat is False:
            LOGGER.warning('%s: SET_MODE HEAT ignored — this unit does not '
                           'support heating', self.address)
            return
        try:
            self.client.control_device(self.device_id,
                                       {'airConJobMode': {'currentJobMode': mode}})
            self.setDriver('GV1', int(val))
        except Exception as e:
            LOGGER.warning('SET_MODE failed: %s', e)

    def cmd_set_fanspeed(self, command):
        val = extract_value(command)
        speeds = ['AUTO', 'LOW', 'MID', 'HIGH', 'TURBO']
        try:
            speed = speeds[int(val)]
        except (TypeError, ValueError, IndexError):
            return
        try:
            self.client.control_device(self.device_id,
                                       {'airFlow': {'windStrength': speed}})
            self.setDriver('GV2', int(val))
        except Exception as e:
            LOGGER.warning('SET_FANSPEED failed: %s', e)

    commands = {
        'QUERY': LGApplianceBase.cmd_query,
        'DON': cmd_don,
        'DOF': cmd_dof,
        'SET_TEMP_COOL': cmd_set_temp_cool,
        'SET_TEMP_HEAT': cmd_set_temp_heat,
        'SET_MODE': cmd_set_mode,
        'SET_FANSPEED': cmd_set_fanspeed,
    }


class LGAirConditionerCoolOnly(LGAirConditioner):
    """Identical behavior to LGAirConditioner — exists only so udi_interface
    can register a distinct class for the LG_AC_COOLONLY nodeDef (the
    framework keys node classes by their `id`, so a single class can't serve
    two nodeDefIds). Drops the heat setpoint driver and command."""
    id = 'LG_AC_COOLONLY'
    _is_cool_only = True

    drivers = [d for d in LGAirConditioner.drivers if d['driver'] != 'CLISPH']

    commands = {k: v for k, v in LGAirConditioner.commands.items()
                if k != 'SET_TEMP_HEAT'}
