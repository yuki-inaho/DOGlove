"""Check that shared settings cannot silently select unsupported CAD geometry.

Run without SolidCraft or third-party Python packages:
    python -m unittest discover -s docs/design/xl430/cad -p test_config_contract.py -v

These tests concern CAD input compatibility. Numerical controller behaviour and
media reproduction are checked by the separate study and media test commands.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import build_cad


SOURCE_CONFIG = Path(__file__).parents[1] / "config.json"


class GeometryConfigContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads(SOURCE_CONFIG.read_text(encoding="utf-8"))
        self.temporary = tempfile.TemporaryDirectory(prefix="xl430-cad-contract-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def config_path(self, data: dict | None = None) -> Path:
        path = self.directory / "config.json"
        path.write_text(json.dumps(self.data if data is None else data), encoding="utf-8")
        return path

    def test_reference_dimensions_and_identity_are_preserved(self) -> None:
        layout = build_cad.layout_from_config(self.config_path())
        self.assertEqual((layout.motor_w, layout.motor_d, layout.motor_h), (28.5, 34.0, 46.5))
        self.assertEqual(layout.horn_r, 10.25)
        self.assertEqual(layout.fingers, tuple(f["name"] for f in self.data["fingers"]))
        self.assertEqual(layout.physical_ids, tuple(f["physical_id"] for f in self.data["fingers"]))
        self.assertEqual(layout.bus_ids, tuple(f["bus_id"] for f in self.data["fingers"]))

    def test_names_ids_and_noncontiguous_subset_remain_configurable(self) -> None:
        self.data["fingers"][0].update(name="pollex", physical_id=41, bus_id=200)
        layout = build_cad.layout_from_config(self.config_path()).select(("ring", "pollex"))
        self.assertEqual(layout.fingers, ("pollex", "ring"))
        self.assertEqual(layout.physical_ids, (41, 3))
        self.assertEqual(layout.bus_ids, (200, 13))
        self.assertEqual((layout.motor_w, layout.motor_d, layout.motor_h), (28.5, 34.0, 46.5))

    def test_default_radius_changes_are_rejected(self) -> None:
        for field in ("motor_radius_m", "joint_radius_m"):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                data["defaults"][field] = 0.013
                with self.assertRaisesRegex(ValueError, field):
                    build_cad.layout_from_config(self.config_path(data))

    def test_per_finger_radius_changes_are_rejected(self) -> None:
        for field in ("motor_radius_m", "joint_radius_m"):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                data["fingers"][3][field] = 0.013
                with self.assertRaisesRegex(ValueError, f"ring: {field}"):
                    build_cad.layout_from_config(self.config_path(data))

    def test_effective_per_finger_override_takes_precedence(self) -> None:
        self.data["defaults"]["motor_radius_m"] = 0.013
        for finger in self.data["fingers"]:
            finger["motor_radius_m"] = 0.012
        build_cad.layout_from_config(self.config_path())

    def test_nonfinite_or_malformed_radius_is_rejected(self) -> None:
        for value in (float("nan"), float("inf"), None, True, "0.012", -0.012):
            with self.subTest(value=value):
                data = copy.deepcopy(self.data)
                data["defaults"]["motor_radius_m"] = value
                with self.assertRaisesRegex(ValueError, "motor_radius_m"):
                    build_cad.layout_from_config(self.config_path(data))

    def test_different_motor_model_cannot_reuse_xl430_case(self) -> None:
        for model in ("OTHER-MOTOR", "XL430-W250-T / unknown modification", None):
            with self.subTest(model=model):
                data = copy.deepcopy(self.data)
                data["motors"]["xl430"]["model"] = model
                with self.assertRaisesRegex(ValueError, "no supported CAD geometry"):
                    build_cad.layout_from_config(self.config_path(data))

    def test_per_finger_model_swap_is_rejected(self) -> None:
        self.data["motors"]["other"] = {"model": "OTHER-MOTOR"}
        self.data["fingers"][3]["motor"] = "other"
        with self.assertRaisesRegex(ValueError, "ring: motor model"):
            build_cad.layout_from_config(self.config_path())

    def test_unknown_selected_motor_key_is_rejected(self) -> None:
        for target in (self.data["defaults"], self.data["fingers"][3]):
            with self.subTest(target=target.get("name", "defaults")):
                previous = target.get("motor")
                target["motor"] = "missing-profile"
                with self.assertRaisesRegex(ValueError, "unknown selected motor profile"):
                    build_cad.layout_from_config(self.config_path())
                if previous is None:
                    del target["motor"]
                else:
                    target["motor"] = previous

    def test_known_speed_only_comparison_keeps_same_geometry(self) -> None:
        reference = build_cad.layout_from_config(self.config_path())
        self.data["fingers"][3]["motor"] = "slow_comparison"
        comparison = build_cad.layout_from_config(self.config_path())
        self.assertEqual(build_cad.layout_script(comparison), build_cad.layout_script(reference))

    def test_unused_motor_profiles_do_not_change_geometry_contract(self) -> None:
        self.data["motors"]["unused"] = {"model": "OTHER-MOTOR"}
        build_cad.layout_from_config(self.config_path())

    def test_invalid_geometry_is_rejected_before_cli_or_output(self) -> None:
        self.data["defaults"]["joint_radius_m"] = 0.013
        output = self.directory / "not_created"
        with mock.patch.object(build_cad, "Runner") as runner:
            with self.assertRaisesRegex(ValueError, "joint_radius_m"):
                build_cad.build(Path("nonexistent-solidcraft-cli"), output, self.config_path())
            runner.assert_not_called()
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
