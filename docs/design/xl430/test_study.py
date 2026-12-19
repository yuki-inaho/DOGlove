"""Mechanical contracts and counterexamples, with no hardware interaction."""

import copy
import itertools
import json
import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from study import (
    HERE, Observation, TorqueTarget, asymmetric_example, calibrated_angle, controller_step,
    envelope, load_design, motion, normal_force_residual, observation_fault,
    raw_angle, simulate, summary, torque_from_measurement, write_csv,
)


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = load_design()
        cls.index = cls.design.select(["index"])[0]

    def test_independent_sizing_numbers(self):
        e = envelope(self.index)
        self.assertAlmostEqual(e["motor_excursion_rad"], 1.9)
        self.assertAlmostEqual(e["single_cable_excursion_m"], .0228)
        self.assertAlmostEqual(e["required_motor_speed_rad_s_nominal"], .6)
        self.assertAlmostEqual(e["required_motor_speed_rad_s_low_spring_rate"], 11/18)
        self.assertAlmostEqual(e["required_motor_torque_nm_assuming_efficiency"], .125)
        self.assertAlmostEqual(e["nominal_soft_energy_j"], .0125)
        self.assertAlmostEqual(e["equivalent_force_n_constrained_rig"], 4/7)

    def test_angle_ratio_and_torque_ratio_are_reciprocal(self):
        variant = replace(self.index, motor_radius_m=.018)
        e = envelope(variant)
        self.assertAlmostEqual(e["angle_ratio_phi_per_theta"], 1.5)
        self.assertAlmostEqual(e["ideal_torque_ratio"], 2/3)
        self.assertAlmostEqual(e["required_motor_torque_nm_assuming_efficiency"], .1875)
        self.assertAlmostEqual(e["required_motor_speed_rad_s_nominal"], .4)
        self.assertAlmostEqual(e["single_cable_excursion_m"], .0228)

    def test_limiter_allowance_and_low_spring_counterexample(self):
        e = envelope(self.index)
        self.assertAlmostEqual(e["worst_static_slip_deflection_rad"], 7/18)
        self.assertAlmostEqual(e["remaining_elastic_angle_rad"], 1/9)
        self.assertAlmostEqual(e["spring_torque_at_soft_limit_nm_low_rate"], .09)
        self.assertLess(e["spring_torque_at_soft_limit_nm_low_rate"], self.index.torque_command_limit_nm)
        with self.assertRaisesRegex(ValueError, "mechanical elastic"):
            replace(self.index, spring_mechanical_limit_rad=.25)

    def test_all_31_subsets_preserve_physical_ids(self):
        fingers = self.design.fingers
        count = 0
        for size in range(1, 6):
            for subset in itertools.combinations(fingers, size):
                names = [f.name for f in subset]
                selected = self.design.select(list(reversed(names)))
                self.assertEqual([f.physical_id for f in selected], [f.physical_id for f in subset])
                self.assertEqual([f.bus_id for f in selected], [f.bus_id for f in subset])
                count += 1
        self.assertEqual(count, 31)
        self.assertEqual(summary(self.design, ["ring", "thumb"])["physical_ids"], [0, 3])
        self.assertEqual(summary(self.design, ["ring", "thumb"])["direct_joint_angle_channels"], 9)
        self.assertEqual(summary(self.design)["direct_joint_angle_channels"], 21)

    def test_independent_finger_names_and_motor_parameters(self):
        alias = replace(self.index, name="test_contact", physical_id=42, bus_id=100,
                        spring_nm_rad=.5, spring_soft_limit_rad=.25,
                        motor=replace(self.index.motor, command_speed_limit_rad_s=.8),
                        motor_sign=-1, mirror_motor_sign=1)
        variant = replace(self.design, fingers=(alias,))
        self.assertEqual(variant.select(["test_contact"])[0].physical_id, 42)
        self.assertAlmostEqual(envelope(alias)["required_motor_speed_rad_s_nominal"], .58)

    def test_invalid_selection_rejected(self):
        for names in ([], ["index", "index"], ["unknown"]):
            with self.assertRaises(ValueError):
                self.design.select(names)

    def test_unsupported_mode_and_estimated_load_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported"):
            replace(self.index.motor, selected_mode=5)
        with self.assertRaisesRegex(ValueError, "not a measured torque"):
            torque_from_measurement(self.index, 0., .1, "present_load")

    def test_nonfinite_parameters_rejected(self):
        for bad in (float("nan"), float("inf"), -.01, 0):
            with self.assertRaises(ValueError):
                replace(self.index, spring_nm_rad=bad)
        with self.assertRaises(ValueError):
            replace(self.index, motor_sign=0)

    def test_duplicate_identity_rejected_by_loader(self):
        data = json.loads((HERE / "config.json").read_text())
        for field in ("name", "bus_id", "physical_id"):
            bad = copy.deepcopy(data)
            bad["fingers"][1][field] = bad["fingers"][0][field]
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.json"
                path.write_text(json.dumps(bad))
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    load_design(path)

    def test_joint_motor_and_spring_angles_are_not_interchangeable(self):
        q, phi = .2, .35
        self.assertAlmostEqual(torque_from_measurement(self.index, q, phi), .06)
        self.assertNotEqual(phi, q)
        # A slipping upstream clutch changes motor angle without changing the spring torque.
        motor_before, motor_after = .35, .55
        self.assertNotEqual(self.index.angle_ratio * motor_before, self.index.angle_ratio * motor_after)
        self.assertAlmostEqual(torque_from_measurement(self.index, q, phi), .06)

    def test_sensor_zero_and_sign_roundtrip(self):
        for sign in (-1, 1):
            for zero in (-.3, 0., 3.14):
                for value in (-.8, .12, .6):
                    self.assertAlmostEqual(calibrated_angle(raw_angle(value, zero, sign), zero, sign), value)

    def test_invalid_observation_holds_goal_and_requests_fault(self):
        baseline = Observation(0., 0., 0., 1., 1., True)
        cases = (
            (replace(baseline, calibrated=False), "uncalibrated"),
            (replace(baseline, phi=None), "missing_or_nonfinite"),
            (replace(baseline, q=float("nan")), "missing_or_nonfinite"),
            (replace(baseline, timestamp=.97), "stale_or_future"),
            (replace(baseline, timestamp=1.01), "stale_or_future"),
            (replace(baseline, phi=.26), "spring_soft_range"),
        )
        for sample, reason in cases:
            command = controller_step(self.index, sample, .1, TorqueTarget(-.08, 1.), 1/240)
            self.assertTrue(command.fault_requested)
            self.assertFalse(command.valid)
            self.assertEqual(command.canonical_angle, .1)
            self.assertEqual(command.fault_reason, reason)

    def test_exact_soft_boundary_is_allowed_but_dynamic_margin_is_needed(self):
        sample = Observation(0., -.25, .5, 1., 1., True)
        self.assertEqual(observation_fault(self.index, sample), "")
        dt = 1/240
        command = controller_step(self.index, sample, -.25, TorqueTarget(-.1, 1.), dt)
        self.assertTrue(command.valid)
        # Apply the same stated first-order lag for one tick after a sudden q velocity.
        phi_next = -.25 + dt * (command.canonical_angle + .25) / self.index.motor.position_lag_s
        q_next = .5 * dt
        next_sample = Observation(q_next, phi_next, .5, 1+dt, 1+dt, True)
        self.assertEqual(observation_fault(self.index, next_sample), "spring_soft_range")

    def test_fresh_sensor_does_not_validate_a_stale_target(self):
        sample = Observation(0., 0., 0., 1., 1., True)
        command = controller_step(self.index, sample, 0., TorqueTarget(-.08, .97), 1/240)
        self.assertEqual(command.fault_reason, "target_stale_or_future")
        self.assertTrue(command.fault_requested)
        self.assertFalse(command.valid)
        self.assertEqual(command.canonical_angle, 0.)
        for target in (TorqueTarget(None, 1.), TorqueTarget(-.08, None), TorqueTarget(-.08, 1.01)):
            self.assertTrue(controller_step(self.index, sample, 0., target, 1/240).fault_requested)

    def test_rejected_torque_rate_uses_up_the_motor_speed_margin(self):
        previous = replace(self.index, torque_slew_nm_s=.1)
        e = envelope(previous)
        self.assertAlmostEqual(e["required_motor_speed_rad_s_nominal"], .75)
        self.assertGreater(e["required_motor_speed_rad_s_low_spring_rate"], e["configured_motor_speed_rad_s"])

    def test_prescribed_motion_respects_design_joint_range_and_speed(self):
        for tick in range(3361):
            q, q_dot, _ = motion(tick/240)
            self.assertLessEqual(abs(q_dot), .5)
            self.assertLessEqual(q, .6)
            self.assertGreaterEqual(q, -.8)

    def test_free_passive_axis_prevents_exact_normal_force(self):
        residual = normal_force_residual((-.175, -.105, -.045), 0, .4)
        self.assertEqual(residual[0], 0.)
        self.assertAlmostEqual(residual[1], .042)
        self.assertAlmostEqual(residual[2], .018)
        self.assertEqual(normal_force_residual((-.175,), 0, .4), (0.,))


class SimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = load_design()
        cls.original = simulate(cls.design)
        cls.mirrored = simulate(cls.design, mirrored=True)

    def test_five_fingers_and_mirror_are_numerically_correspondent(self):
        self.assertEqual(len(self.original), 5 * 337)
        self.assertEqual(len(self.original), len(self.mirrored))
        for a, b in zip(self.original, self.mirrored):
            self.assertEqual(a["physical_id"], b["physical_id"])
            for field in ("time_s", "q_rad", "phi_rad", "delta_rad", "tau_target_nm", "tau_actual_nm", "tip_x_m"):
                self.assertAlmostEqual(a[field], b[field], places=12)
            self.assertAlmostEqual(a["tip_y_m"], -b["tip_y_m"], places=12)
            self.assertAlmostEqual(a["goal_raw_rad"] + b["goal_raw_rad"], 2*math.pi, places=12)

    def test_single_and_nonconsecutive_pair_preserve_full_model_result(self):
        for names in (["index"], ["thumb", "ring"]):
            reduced = simulate(self.design, names)
            expected = [r for r in self.original if r["finger"] in names]
            self.assertEqual(reduced, expected)

    def test_asymmetric_output_limit_breaks_force_symmetry(self):
        variant = simulate(asymmetric_example(self.design, "index"), ["index"], mirrored=True)
        original = [r for r in self.original if r["finger"] == "index"]
        self.assertTrue(all(a["q_rad"] == b["q_rad"] for a, b in zip(original, variant)))
        peak_difference = max(abs(a["tau_actual_nm"]-b["tau_actual_nm"]) for a, b in zip(original, variant))
        self.assertGreater(peak_difference, .035)

    def test_motor_speed_change_is_a_real_counterexample(self):
        finger = self.design.select(["index"])[0]
        slow = replace(finger, motor=replace(finger.motor, command_speed_limit_rad_s=.2))
        variant = replace(self.design, fingers=(slow,))
        rows = simulate(variant)
        first = next(r for r in rows if r["fault_requested"])
        self.assertLess(first["time_s"], 13.)
        self.assertEqual(first["fault_reason"], "spring_soft_range")

    def test_fault_does_not_imply_zero_physical_torque(self):
        rows = [r for r in self.original if r["finger"] == "index"]
        first = next(r for r in rows if r["fault_requested"])
        self.assertEqual(first["time_s"], 13.)
        self.assertEqual(first["fault_reason"], "stale_or_future")
        self.assertGreater(abs(rows[-1]["tau_actual_nm"]), 1e-6)
        self.assertAlmostEqual(rows[-1]["tau_actual_nm"], first["tau_actual_nm"], places=12)
        self.assertFalse(rows[-1]["torque_command_permitted"])

    def test_position_goals_and_torque_slew_fit_configured_limits(self):
        for finger in self.design.fingers:
            rows = [r for r in self.original if r["finger"] == finger.name]
            for a, b in zip(rows, rows[1:]):
                dt = b["control_time_s"]-a["control_time_s"]
                self.assertLessEqual(abs(b["tau_target_nm"]-a["tau_target_nm"]), finger.torque_slew_nm_s*dt + 1e-12)
                self.assertLessEqual(abs(b["theta_command_rad"]-a["theta_command_rad"]), finger.motor.command_speed_limit_rad_s*dt + 1e-12)
                self.assertGreaterEqual(b["goal_position_ticks"], 0)
                self.assertLess(b["goal_position_ticks"], finger.motor.position_counts_per_turn)

    def test_integration_control_and_video_clocks_are_distinct(self):
        self.assertEqual(self.design.simulation["integration_hz"], 1200)
        self.assertEqual(self.design.simulation["controller_hz"], 100)
        self.assertEqual(self.design.simulation["output_hz"], 24)
        rows = simulate(self.design, ["index"], sample_every=1)
        for row in rows[:120]:
            self.assertAlmostEqual(row["control_time_s"] * 100, round(row["control_time_s"] * 100), places=10)
            self.assertGreaterEqual(row["time_s"], row["control_time_s"] - 1e-12)
            self.assertLess(row["time_s"]-row["control_time_s"], .01 + 1e-12)

    def test_csv_preserves_numeric_values_and_identity(self):
        import csv
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "motion.csv"
            write_csv(self.original, path)
            with path.open(newline="", encoding="utf-8") as stream:
                reread = list(csv.DictReader(stream))
            self.assertEqual(len(reread), len(self.original))
            for old, new in zip(self.original, reread):
                self.assertEqual(old["finger"], new["finger"])
                self.assertEqual(old["physical_id"], int(new["physical_id"]))
                self.assertEqual(old["tau_actual_nm"], float(new["tau_actual_nm"]))


if __name__ == "__main__":
    unittest.main()
