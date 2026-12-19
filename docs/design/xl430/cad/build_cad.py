"""Rebuild and check the XL430 concept geometry with SolidCraft 0.64.0.

This is an offline geometric design tool, not a printer release or motor driver.
The CLI path is explicit; no substitute CAD kernel is used. All lengths are mm.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict, replace
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zlib


TOL = 0.001
EXPECTED_CLI = "solidcraft-cli 0.64.0"
OFFICIAL_BINARY_SHA256 = "0cb7b6643b3b9157b8c6ea21a2a1d733bdb0fe4c1ca83aa8bd62b0b30dac5d0e"
REFERENCE_EFFECTIVE_RADIUS_M = 0.012
REFERENCE_MOTOR_MODELS = frozenset({
    "XL430-W250-T",
    # This explicitly named comparison changes command speed, not the case.
    "XL430-W250-T / deliberately lower configured speed",
})


def validate_geometry_contract(data: dict) -> None:
    """Reject a numerical configuration that the reference CAD cannot represent.

    Names and IDs are configurable; the present geometry has a deliberately
    narrower contract. Validate the effective per-finger values, including
    defaults, before producing any files. The 13 mm drum generated separately
    is a shape-editing example, not evidence of whole-device configuration
    support. A new motor model needs a drawing-backed geometry implementation.
    """
    defaults = data.get("defaults")
    motors = data.get("motors")
    if not isinstance(defaults, dict) or not isinstance(motors, dict):
        raise ValueError("CAD requires the numerical defaults and motor profiles")
    for entry in data["fingers"]:
        fields = {**defaults, **entry}
        name = fields.get("name", "<unnamed>")
        key = fields.get("motor")
        if not isinstance(key, str) or key not in motors:
            raise ValueError(f"{name}: unknown selected motor profile {key!r}")
        profile = motors[key]
        model = profile.get("model") if isinstance(profile, dict) else None
        if not isinstance(model, str) or model not in REFERENCE_MOTOR_MODELS:
            raise ValueError(
                f"{name}: motor model {model!r} has no supported CAD geometry; "
                "update the case and horn from its official drawing first"
            )
        for field in ("motor_radius_m", "joint_radius_m"):
            radius = fields.get(field)
            if (type(radius) not in (int, float) or not math.isfinite(radius)
                    or not math.isclose(radius, REFERENCE_EFFECTIVE_RADIUS_M,
                                        rel_tol=0, abs_tol=1e-12)):
                raise ValueError(
                    f"{name}: {field}={radius!r} is unsupported by the reference CAD; "
                    "both effective radii must be 0.012 m. Update the drum, "
                    "joint-side mechanism and geometric checks before using another radius"
                )


@dataclass(frozen=True)
class Layout:
    """Case geometry comes from the reference drawing; margins are proposals."""

    fingers: tuple[str, ...]
    physical_ids: tuple[int, ...]
    bus_ids: tuple[int, ...]
    pitch: float = 48.0
    motor_w: float = 28.5
    motor_d: float = 34.0
    motor_h: float = 46.5
    axis_top: float = 11.25
    horn_r: float = 10.25
    front_horn: float = 3.9
    rear_horn: float = 3.0
    drum_r: float = 16.0
    drum_depth: float = 12.0
    drum_gap: float = 2.0
    cable_depth: float = 20.0
    cable_gap: float = 2.0
    base_t: float = 4.0
    under_gap: float = 2.0
    edge: float = 8.0

    def validate(self) -> None:
        if (not self.fingers or len(self.fingers) != len(self.physical_ids)
                or len(self.fingers) != len(self.bus_ids)):
            raise ValueError("Each finger requires a physical ID and a distinct bus ID field")
        if len(self.fingers) > 5 or len(set(self.fingers)) != len(self.fingers):
            raise ValueError("Use one to five distinct finger names")
        if any(not re.fullmatch(r"[a-z][a-z0-9_]*", f) for f in self.fingers):
            raise ValueError("Finger names must be stable lower-case identifiers")
        if len(set(self.physical_ids)) != len(self.physical_ids):
            raise ValueError("Physical IDs must be unique")
        if any(type(i) is not int or i < 0 for i in self.physical_ids):
            raise ValueError("Physical IDs must be nonnegative integers")
        if len(set(self.bus_ids)) != len(self.bus_ids):
            raise ValueError("Bus IDs must be unique")
        if any(type(i) is not int or not 0 <= i <= 252 for i in self.bus_ids):
            raise ValueError("Bus IDs must be integers 0..252")
        for key, value in asdict(self).items():
            if key not in ("fingers", "physical_ids", "bus_ids"):
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"{key} must be positive and finite")
        if self.pitch < max(self.motor_w, 2 * self.drum_r) + 8:
            raise ValueError("Pitch leaves less than the proposed 8 mm service gap")
        if not 0 < self.axis_top < self.motor_h:
            raise ValueError("The axis datum must be within the case height")

    def centre(self, index: int) -> float:
        return (index - (len(self.fingers) - 1) / 2) * self.pitch

    def identity(self, index: int) -> str:
        return f"{self.fingers[index]}_phys{self.physical_ids[index]}_bus{self.bus_ids[index]}"

    def select(self, names: tuple[str, ...]) -> "Layout":
        """Keep source order and both identity fields when fingers are removed."""
        if not names or len(names) != len(set(names)) or not set(names) <= set(self.fingers):
            raise ValueError("Select distinct existing finger names")
        indices = [i for i, name in enumerate(self.fingers) if name in names]
        result = replace(self, fingers=tuple(self.fingers[i] for i in indices),
                         physical_ids=tuple(self.physical_ids[i] for i in indices),
                         bus_ids=tuple(self.bus_ids[i] for i in indices))
        result.validate()
        return result

    @property
    def z0(self) -> float:
        return self.base_t + self.under_gap

    @property
    def axis_z(self) -> float:
        return self.z0 + self.motor_h - self.axis_top

    @property
    def front(self) -> float:
        return -self.motor_d / 2 - self.front_horn - self.drum_gap - self.drum_depth

    @property
    def rear(self) -> float:
        return self.motor_d / 2 + self.rear_horn + self.cable_gap + self.cable_depth


class Runner:
    def __init__(self, cli: Path):
        self.cli = cli.resolve()
        self.records: list[dict] = []

    def call(self, *args: object, json_result: bool = True):
        command = [str(self.cli), *map(str, args)]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=90)
        self.records.append({"command": command, "exit_code": completed.returncode,
                             "stderr": completed.stderr})
        if completed.returncode:
            raise RuntimeError(f"SolidCraft failed: {command}\n{completed.stderr}")
        return json.loads(completed.stdout) if json_result else completed.stdout.strip()


def layout_from_config(config: Path) -> Layout:
    """Use shared identities, while rejecting unsupported geometry settings."""
    data = json.loads(config.read_text())
    if data.get("schema") != "doglove-xl430-study/1":
        raise ValueError("Expected the XL430 study configuration schema")
    validate_geometry_contract(data)
    fingers = data["fingers"]
    layout = Layout(tuple(f["name"] for f in fingers),
                    tuple(f["physical_id"] for f in fingers),
                    tuple(f["bus_id"] for f in fingers))
    layout.validate()
    return layout


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def close(actual: float, expected: float, label: str) -> None:
    if not math.isclose(actual, expected, rel_tol=0, abs_tol=TOL):
        raise ValueError(f"{label}: expected {expected}, got {actual}")


def bbox(body: dict, low: list[float], high: list[float]) -> None:
    if not body["closed"]:
        raise ValueError(f"Open body: {body['name']}")
    for key, expected in (("min", low), ("max", high)):
        for axis, (actual, target) in enumerate(zip(body["bbox"][key], expected)):
            close(actual, target, f"{body['name']} {key}[{axis}]")


def step_circles(path: Path) -> list[dict]:
    """Narrow parser for this CLI's analytic AP242 circles; rejects unknown data."""
    text = path.read_text()
    if "SI_UNIT(.MILLI.,.METRE.)" not in text:
        raise ValueError("Expected millimetre STEP")
    entities = dict(re.findall(r"^(#\d+)=(.*);$", text, re.M))
    found = []
    for placement, radius in re.findall(r"=CIRCLE\('',(#\d+),([^)]+)\);", text):
        refs = re.findall(r"#\d+", entities[placement])
        point, direction = entities[refs[0]], entities[refs[1]]
        if not point.startswith("CARTESIAN_POINT") or not direction.startswith("DIRECTION"):
            raise ValueError("Unexpected STEP circle placement")
        xyz = [float(v) for v in point.split("(")[-1].rstrip(")").split(",")]
        axis = [float(v) for v in direction.split("(")[-1].rstrip(")").split(",")]
        found.append({"center": xyz, "axis": axis, "radius": float(radius)})
    return found


def check_drum(runner: Runner, step: Path, groove_radius: float) -> dict:
    measured = runner.call("eval", step)
    if measured["body_count"] != 1:
        raise ValueError("Expected one closed drum")
    bbox(measured["bodies"][0], [-15, -15, 0], [15, 15, 8])
    holes = runner.call("exec", "--in", step, "inspect.holes", "{}")
    if holes["unchecked"] or len(holes["holes"]) != 5:
        raise ValueError("All five holes must be measured")
    actual = sorted((round(h["center"][0], 4), round(h["center"][1], 4),
                     round(h["diameter"], 4)) for h in holes["holes"])
    expected = sorted([(-8, 0, 2.2), (8, 0, 2.2), (0, -8, 2.2),
                       (0, 8, 2.2), (0, 0, 8.4)])
    if actual != expected:
        raise ValueError(f"Wrong hole placement: {actual}")
    for hole in holes["holes"]:
        close(hole["depth"], 8, "Through-hole depth")
        if not hole["through"] or hole["off_normal"]:
            raise ValueError("Expected axial through-holes")
    circles = [c for c in step_circles(step)
               if math.isclose(c["radius"], groove_radius, abs_tol=TOL)]
    zs = sorted(set(round(c["center"][2], 4) for c in circles))
    if zs != [2, 3, 5, 6]:
        raise ValueError(f"Groove edge locations are wrong: {zs}")
    for circle in circles:
        close(circle["center"][0], 0, "Groove centre x")
        close(circle["center"][1], 0, "Groove centre y")
        close(abs(circle["axis"][2]), 1, "Groove axis")
    outside_web = groove_radius - 8 - 1.1
    inside_web = 8 - 1.1 - 4.2
    if min(outside_web, inside_web) < 2:
        raise ValueError("Proposed 2 mm radial web requirement not met")
    return {"closed_bodies": 1, "holes": actual, "groove_edge_z_mm": zs,
            "groove_radius_mm": groove_radius,
            "outside_web_mm": round(outside_web, 6),
            "inside_web_mm": round(inside_web, 6),
            "strength_tested": False, "status": "PASS"}


def layout_script(layout: Layout) -> dict:
    layout.validate()
    commands = []

    def add(command: str, **params):
        commands.append({"command": command, "params": params})

    for name, value in asdict(layout).items():
        if name not in ("fingers", "physical_ids", "bus_ids"):
            add("parameters.add", name=name, expression=f"{value} mm")
    add("parameters.add", name="z0", expression="base_t+under_gap")
    add("parameters.add", name="axis_z", expression="z0+motor_h-axis_top")
    add("parameters.add", name="front", expression="-motor_d/2-front_horn-drum_gap-drum_depth")
    add("parameters.add", name="rear", expression="motor_d/2+rear_horn+cable_gap+cable_depth")
    count = len(layout.fingers)
    add("solid.box", length=f"{count-1}*pitch+max(motor_w,2*drum_r)+2*edge",
        width="rear-front+2*edge", height="base_t",
        center=[0, "(front+rear)/2", "base_t/2"], operation="new", body_name="BaseConcept")
    add("appearance.assign", bodies=["BaseConcept"], color="#8ba5bb")
    for index in range(len(layout.fingers)):
        root = layout.identity(index)
        x = f"{index-(count-1)/2}*pitch"
        add("solid.box", length="motor_w", width="motor_d", height="motor_h",
            center=[x, 0, "z0+motor_h/2"], operation="new", body_name=root+"_Case")
        add("appearance.assign", bodies=[root+"_Case"], color="#34465d")
        for label, axis, y, height in (("FrontHorn", [0, -1, 0], "-motor_d/2", "front_horn"),
                                        ("RearHorn", [0, 1, 0], "motor_d/2", "rear_horn")):
            add("solid.cylinder", radius="horn_r", height=height, base=[x, y, "axis_z"],
                axis=axis, operation="new", body_name=root+"_"+label)
        add("solid.cylinder", radius="drum_r", height="drum_depth",
            base=[x, "-motor_d/2-front_horn-drum_gap", "axis_z"],
            axis=[0, -1, 0], operation="new", body_name=root+"_DrumSpace")
        add("appearance.assign", bodies=[root+"_DrumSpace"], color="#d18b3a")
        add("solid.box", length="motor_w", width="cable_depth", height="motor_h",
            center=[x, "motor_d/2+rear_horn+cable_gap+cable_depth/2", "z0+motor_h/2"],
            operation="new", body_name=root+"_CableSpace")
        add("appearance.assign", bodies=[root+"_CableSpace"], color="#5aa69d")
    return {"commands": commands}


def check_layout(runner: Runner, step: Path, layout: Layout) -> dict:
    layout.validate()
    measured = runner.call("eval", step)
    bodies = {b["name"]: b for b in measured["bodies"]}
    expected_count = 5 * len(layout.fingers) + 1
    if len(bodies) != expected_count or measured["body_count"] != expected_count:
        raise ValueError("Wrong number of named allocation bodies")
    if not all(b["closed"] for b in bodies.values()):
        raise ValueError("Open layout body")
    half_width = ((len(layout.fingers)-1)*layout.pitch
                  + max(layout.motor_w, 2*layout.drum_r))/2 + layout.edge
    bbox(bodies["BaseConcept"], [-half_width, layout.front-layout.edge, 0],
         [half_width, layout.rear+layout.edge, layout.base_t])
    for i in range(len(layout.fingers)):
        x = layout.centre(i)
        root = layout.identity(i)
        bbox(bodies[root+"_Case"], [x-layout.motor_w/2, -layout.motor_d/2, layout.z0],
             [x+layout.motor_w/2, layout.motor_d/2, layout.z0+layout.motor_h])
        for label, low_y, high_y in (
            ("FrontHorn", -layout.motor_d/2-layout.front_horn, -layout.motor_d/2),
            ("RearHorn", layout.motor_d/2, layout.motor_d/2+layout.rear_horn),
        ):
            bbox(bodies[root+"_"+label],
                 [x-layout.horn_r, low_y, layout.axis_z-layout.horn_r],
                 [x+layout.horn_r, high_y, layout.axis_z+layout.horn_r])
        bbox(bodies[root+"_DrumSpace"],
             [x-layout.drum_r, layout.front, layout.axis_z-layout.drum_r],
             [x+layout.drum_r, layout.front+layout.drum_depth, layout.axis_z+layout.drum_r])
        bbox(bodies[root+"_CableSpace"],
             [x-layout.motor_w/2, layout.rear-layout.cable_depth, layout.z0],
             [x+layout.motor_w/2, layout.rear, layout.z0+layout.motor_h])
    interference = runner.call("exec", "--in", step, "inspect.interference", "{}")
    if (interference["count"] or interference["unchecked"] or interference["truncated"]
            or interference["budget_exceeded"]):
        raise ValueError("Incomplete or nonzero allocation interference check")
    return {"finger_mapping": [{"name": name, "physical_id": physical, "bus_id": bus}
                               for name, physical, bus in zip(layout.fingers, layout.physical_ids, layout.bus_ids)],
            "case_centres_x_mm": [layout.centre(i) for i in range(len(layout.fingers))],
            "pitch_mm": layout.pitch, "closed_bodies": len(bodies),
            "all_body_bboxes_checked": True,
            "base_width_mm": 2*half_width,
            "base_depth_mm": layout.rear-layout.front+2*layout.edge,
            "front_clearance_mm": layout.drum_gap,
            "rear_clearance_mm": layout.cable_gap,
            "interference": interference, "status": "PASS",
            "manufacturing_release": False}


def check_png_not_uniform(path: Path) -> dict:
    """Reject the observed all-black renderer failure; this is not visual approval."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Snapshot is not a PNG")
    offset, compressed, header = 8, bytearray(), None
    while offset < len(data):
        length = struct.unpack(">I", data[offset:offset+4])[0]
        kind, payload = data[offset+4:offset+8], data[offset+8:offset+8+length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            compressed.extend(payload)
        offset += 12+length
    if header is None:
        raise ValueError("PNG has no header")
    width, height, bits, color, compression, filtering, interlace = header
    if bits != 8 or color not in (2, 6) or (compression, filtering, interlace) != (0, 0, 0):
        raise ValueError("Unexpected snapshot PNG format")
    channels = 3 if color == 2 else 4
    stride, decoded = width*channels, zlib.decompress(compressed)
    if len(decoded) != (stride+1)*height:
        raise ValueError("Truncated PNG scanlines")
    previous, lower, upper = bytearray(stride), 255, 0
    for row_id in range(height):
        row_start = row_id*(stride+1)
        kind = decoded[row_start]
        row = bytearray(decoded[row_start+1:row_start+1+stride])
        for i in range(stride):
            left, up = (row[i-channels] if i >= channels else 0), previous[i]
            upper_left = previous[i-channels] if i >= channels else 0
            if kind == 0:
                predictor = 0
            elif kind == 1:
                predictor = left
            elif kind == 2:
                predictor = up
            elif kind == 3:
                predictor = (left+up)//2
            elif kind == 4:
                p = left+up-upper_left
                distances = (abs(p-left), abs(p-up), abs(p-upper_left))
                predictor = (left, up, upper_left)[distances.index(min(distances))]
            else:
                raise ValueError("Invalid PNG row filter")
            row[i] = (row[i]+predictor) % 256
            if i % channels < 3:
                lower, upper = min(lower, row[i]), max(upper, row[i])
        previous = row
    if upper-lower < 32:
        raise ValueError("Nearly uniform snapshot; visual inspection is required")
    return {"width": width, "height": height, "rgb_range": [lower, upper],
            "uniform_failure_rejected": True, "visual_review_required": True}


def snapshot(runner: Runner, design: Path, output: Path) -> dict:
    runner.call("snapshot", design, "--out", output, "--width", 1100,
                "--height", 720, "--view", "iso", "--no-grid", "--no-axes")
    return check_png_not_uniform(output)


def build(cli: Path, output: Path, config: Path) -> None:
    inventory = layout_from_config(config)
    runner = Runner(cli)
    version = runner.call("--version", json_result=False)
    if version != EXPECTED_CLI:
        raise ValueError(f"Expected {EXPECTED_CLI}, got {version}")
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(config, output / "source_config.json")
    report = {"cli": version, "official_archive_sha256": OFFICIAL_BINARY_SHA256,
              "source_config": str(config.resolve()),
              "source_config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
              "geometry_contract": {
                  "supported_motor_model_labels": sorted(REFERENCE_MOTOR_MODELS),
                  "motor_and_joint_effective_radius_m": REFERENCE_EFFECTIVE_RADIUS_M,
                  "configuration_scope": "finger identities and selection; fixed XL430 reference geometry",
                  "drum_r13_scope": "isolated shape-editing example, not shared-config support",
              },
              "geometry_tolerance_mm": TOL, "results": {}, "physical_validation": False}
    try:
        drum_script = Path(__file__).with_name("drum.json")
        shutil.copyfile(drum_script, output / "drum.json")
        for label, effective_r in (("drum", 12), ("drum_r13", 13)):
            args = ["run", drum_script] if label == "drum" else ["run", "--in", output / "drum.sc"]
            measured = runner.call(*args, "--param", f"effective_r={effective_r}",
                                   "--param-check", "strict", "--save", output/f"{label}.sc",
                                   "--out", output/f"{label}.step")
            write_json(output/f"{label}.measure.json", measured)
            report["results"][label] = check_drum(runner, output/f"{label}.step", effective_r-.3)
        report["results"]["drum"]["snapshot"] = snapshot(runner, output / "drum.sc", output / "drum.png")
        with tempfile.TemporaryDirectory(prefix="xl430-cad-negative-") as temporary:
            negative = Path(temporary) / "drum_r10.step"
            runner.call("run", "--in", output / "drum.sc", "--param", "effective_r=10",
                        "--out", negative)
            try:
                check_drum(runner, negative, 9.7)
            except ValueError as error:
                if "2 mm radial web" not in str(error):
                    raise
                report["results"]["drum_r10_negative"] = {"rejected": True,
                    "reason": str(error), "outside_web_mm": 0.6}
            else:
                raise AssertionError("The insufficient-web negative control was accepted")
        layouts = {"layout_1": inventory.select(inventory.fingers[:1])}
        if len(inventory.fingers) > 1:
            second = min(3, len(inventory.fingers)-1)
            names = (inventory.fingers[0], inventory.fingers[second])
            layouts["layout_2"] = inventory.select(tuple(reversed(names)))
        layouts[f"layout_{len(inventory.fingers)}"] = inventory
        for name, layout in layouts.items():
            script = output/f"{name}.json"
            write_json(script, layout_script(layout))
            write_json(output/f"{name}.config.json", asdict(layout))
            measured = runner.call("run", script, "--param-check", "strict", "--save",
                                   output/f"{name}.sc", "--out", output/f"{name}.step")
            write_json(output/f"{name}.measure.json", measured)
            report["results"][name] = check_layout(runner, output/f"{name}.step", layout)
            report["results"][name]["snapshot"] = snapshot(runner, output/f"{name}.sc", output/f"{name}.png")
        if "layout_2" in layouts:
            wide = replace(layouts["layout_2"], pitch=56)
            runner.call("run", "--in", output / "layout_2.sc", "--param", "pitch=56",
                        "--out", output / "layout_2_p56.step")
            report["results"]["layout_2_p56"] = check_layout(runner, output / "layout_2_p56.step", wide)
        try:
            replace(inventory, pitch=30).validate()
        except ValueError as error:
            report["results"]["pitch_negative"] = {"rejected": True, "reason": str(error)}
        else:
            raise AssertionError("Invalid pitch accepted")
        for field in ("physical_ids", "bus_ids"):
            if len(inventory.fingers) > 1:
                values = list(getattr(inventory, field))
                values[1] = values[0]
                try:
                    replace(inventory, **{field: tuple(values)}).validate()
                except ValueError as error:
                    report["results"][f"duplicate_{field}_negative"] = {
                        "rejected": True, "reason": str(error)}
                else:
                    raise AssertionError(f"Duplicate {field} accepted")
        report["status"] = "PASS"
    except Exception as error:
        report["status"] = "FAIL"
        report["error"] = str(error)
        raise
    finally:
        report["commands"] = runner.records
        write_json(output / "verification.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, default=shutil.which("solidcraft-cli"))
    parser.add_argument("--out", type=Path, required=True, help="Fresh output directory; refuses an existing one")
    parser.add_argument("--config", type=Path, default=Path(__file__).parents[1]/"config.json",
                        help="Shared names/IDs; rejects motor models or radii outside the fixed XL430 CAD contract")
    options = parser.parse_args()
    if options.cli is None or not options.cli.is_file():
        parser.error("Supply --cli with the official SolidCraft 0.64.0 executable")
    build(options.cli, options.out.resolve(), options.config.resolve())
