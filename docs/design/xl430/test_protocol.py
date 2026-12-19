"""Tests for the XL430-specific, offline register contract."""
import unittest

from protocol import (
    REGISTERS, decode, initialization_plan, load_as_torque, packet_budget,
    validate_status, decode_watchdog,
)


class ProtocolTests(unittest.TestCase):
    def test_present_load_is_not_current_or_torque(self):
        self.assertEqual((REGISTERS['present_load'].address,
                          REGISTERS['present_load'].size), (126, 2))
        self.assertNotIn('present_current', REGISTERS)
        with self.assertRaises(ValueError):
            load_as_torque(500)

    def test_signed_boundary_values(self):
        self.assertEqual(decode('present_load', b'\x00\x80'), -3276.8)
        self.assertEqual(decode('present_pwm', b'\xff\xff'), -0.113)
        self.assertEqual(decode('present_position', b'\x00\x00\x00\x80'), -2147483648)
        with self.assertRaises(ValueError):
            decode('present_input_voltage', b'\x78')

    def test_voltage_address_and_mode_width(self):
        self.assertEqual(REGISTERS['present_input_voltage'].address, 144)
        self.assertEqual(REGISTERS['operating_mode'].size, 1)
        self.assertAlmostEqual(decode('present_input_voltage', b'\x6f\x00'), 11.1)

    def test_unsupported_mode_and_wrong_model_rejected(self):
        for kw in ({'mode': 5}, {'model_number': 1200}, {'mode': 16}):
            with self.assertRaises(ValueError):
                initialization_plan(pwm_limit=100, **kw)

    def test_initialization_remains_disabled_and_zero(self):
        plan = initialization_plan(pwm_limit=100)
        writes = [a for a in plan if a.kind == 'write']
        self.assertTrue(writes)
        self.assertFalse(any(a.register == 'torque_enable' and a.value != 0 for a in writes))
        names = [a.register for a in writes]
        self.assertLess(names.index('operating_mode'), names.index('goal_pwm'))
        self.assertEqual(next(a.value for a in writes if a.register == 'goal_pwm'), 0)
        self.assertGreater(next(a.value for a in writes if a.register == 'profile_velocity'), 0)
        self.assertGreater(next(a.value for a in writes if a.register == 'profile_acceleration'), 0)
        self.assertEqual(writes[0].register, 'torque_enable')
        self.assertEqual(plan[-1].kind, 'require')

    def test_requires_valid_measured_position_and_limits(self):
        for kw in ({'position': -1}, {'position': 4000}, {'pwm_limit': 0},
                   {'pwm_limit': 886}, {'watchdog_ms': 61}, {'firmware': -1},
                   {'position': True}):
            opts = {'pwm_limit': 100}
            opts.update(kw)
            with self.assertRaises(ValueError):
                initialization_plan(**opts)

    def test_firmware_dependent_startup_register(self):
        for fw in (44, 45):
            writes = [a for a in initialization_plan(pwm_limit=100, firmware=fw)
                      if a.kind == 'write']
            self.assertEqual(any(a.register == 'startup_configuration' for a in writes), fw >= 45)

    def test_latched_watchdog_is_cleared_before_any_goal_write(self):
        watchdog_fault = True
        for action in initialization_plan(pwm_limit=100):
            if action.kind != 'write':
                continue
            if action.register == 'bus_watchdog' and action.value == 0:
                watchdog_fault = False
            if action.register.startswith('goal_'):
                self.assertFalse(watchdog_fault, 'Goal registers are read-only during watchdog fault')

    def test_alert_is_never_silently_accepted(self):
        validate_status(0, 0, 0)
        for values in ((0, 128, 0), (0, 0, 4), (-1, 0, 0), (0, 8, 0)):
            with self.assertRaises(ValueError):
                validate_status(*values)

    def test_watchdog_fault_is_not_a_negative_duration(self):
        self.assertTrue(decode_watchdog(b'\xff').fault)
        self.assertIsNone(decode_watchdog(b'\xff').timeout_ms)
        self.assertEqual(decode_watchdog(b'\x03').timeout_ms, 60)
        with self.assertRaises(ValueError):
            decode('bus_watchdog', b'\xff')

    def test_serial_budget_is_lower_bound(self):
        self.assertEqual(packet_budget(5)['bytes_without_stuffing'], 248)
        self.assertAlmostEqual(packet_budget(5)['serial_time_s'], .00248)
        with self.assertRaises(ValueError):
            packet_budget(0)


if __name__ == '__main__':
    unittest.main()
