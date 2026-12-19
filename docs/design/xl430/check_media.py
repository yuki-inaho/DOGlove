"""Verify existing XL430 study media without generating another video.

Requires Python 3.11+ and the ffprobe/ffmpeg executables. Plotting libraries
are not needed by this checker. The CSV comparison reproduces the same
synthetic model: it does not independently establish physical accuracy.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def close(a: float, b: float) -> bool:
    return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def load_study(path: Path):
    """Load the actual study.py version whose hash has just been checked."""
    name = "doglove_xl430_media_check_study"
    specification = importlib.util.spec_from_file_location(name, path)
    if specification is None or specification.loader is None:
        raise ValueError(f"Cannot import {path.name}")
    module = importlib.util.module_from_spec(specification)
    sys.modules[name] = module
    specification.loader.exec_module(module)
    return module


def run_checked(argv: list[str]) -> dict:
    completed = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    if completed.returncode:
        raise ValueError(f"{Path(argv[0]).name} exited {completed.returncode}: {completed.stderr.strip()}")
    require(not completed.stderr.strip(), f"{Path(argv[0]).name} reported errors: {completed.stderr.strip()}")
    return {"argv": argv, "returncode": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr}


def compare_csv(path: Path, expected: list[dict]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        actual = list(reader)
        require(reader.fieldnames == list(expected[0]), f"{path.name}: CSV columns do not match the study schema")
    require(len(actual) == len(expected), f"{path.name}: expected {len(expected)} rows, found {len(actual)}")
    for number, (row, reference) in enumerate(zip(actual, expected), start=2):
        for key, value in reference.items():
            found = row[key]
            if isinstance(value, int):
                try:
                    valid = int(found) == value and str(int(found)) == found
                except (TypeError, ValueError):
                    valid = False
            elif isinstance(value, float):
                try:
                    valid = close(float(found), value)
                except (TypeError, ValueError):
                    valid = False
            else:
                valid = found == value
            require(valid, f"{path.name}: row {number}, column {key} differs from recomputation")
    return actual


def verify(source_dir: Path) -> dict:
    root = source_dir.resolve(strict=True)
    require(root.is_dir(), "--source-dir must identify a directory")
    manifest_path = root / "generated" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(manifest.get("basis") == "synthetic_not_measured", "Manifest must explicitly identify synthetic media")
    sha_fields = {
        "source_config_sha256": "config.json",
        "study_sha256": "study.py",
        "generator_sha256": "generate.py",
        "csv_sha256": "demo.csv",
        "video_sha256": "demo.mp4",
    }
    observed_hashes = {}
    for field, relative in sha_fields.items():
        actual_hash = sha256(root / relative)
        require(actual_hash == manifest.get(field), f"SHA mismatch: {relative} ({field})")
        observed_hashes[relative] = actual_hash

    study = load_study(root / "study.py")
    design = study.load_design(root / "config.json")
    names = manifest["selected_names"]
    fingers = design.select(names)
    require([finger.name for finger in fingers] == names, "Selected names are not in preserved physical configuration order")
    require(manifest["focus"] in names, "Focus is absent from the selected fingers")
    for field, config_key in (
        ("integration_hz", "integration_hz"),
        ("controller_hz_target_unverified_on_hardware", "controller_hz"),
        ("video_fps", "output_hz"),
    ):
        require(manifest[field] == design.simulation[config_key], f"Manifest/config mismatch: {field}")

    original = study.simulate(design, names)
    reflected = study.simulate(design, names, mirrored=True)
    expected = original + reflected
    rows = compare_csv(root / "demo.csv", expected)
    require(manifest["csv_rows"] == len(rows), "Manifest CSV count differs from actual CSV")
    samples = len(original) // len(fingers)
    counts = Counter((row["finger"], int(row["physical_id"]), int(row["mirrored"])) for row in rows)
    expected_counts = {(finger.name, finger.physical_id, side): samples for finger in fingers for side in (0, 1)}
    require(dict(counts) == expected_counts, "CSV channels are missing, duplicated, or renumbered")
    require(len(rows) == 2 * len(fingers) * samples, "CSV row total does not match physical channels")

    max_mirror_difference = 0.
    for a, b in zip(original, reflected):
        require(a["physical_id"] == b["physical_id"] and a["bus_id"] == b["bus_id"], "Mirror changed a physical identity")
        require(close(a["tip_x_m"], b["tip_x_m"]) and close(a["tip_y_m"], -b["tip_y_m"]), "Tip coordinates do not obey the stated reflection")
        max_mirror_difference = max(max_mirror_difference, abs(a["tau_actual_nm"]-b["tau_actual_nm"]))
    require(close(max_mirror_difference, manifest["max_mirror_torque_difference_nm"]), "Mirror difference differs from manifest")

    focus = manifest["focus"]
    original_focus = [row for row in original if row["finger"] == focus]
    asymmetric = study.simulate(study.asymmetric_example(design, focus), [focus], mirrored=True)
    compare_csv(root / "generated" / "asymmetric.csv", asymmetric)
    max_asymmetric_difference = max(abs(a["tau_actual_nm"]-b["tau_actual_nm"]) for a, b in zip(original_focus, asymmetric))
    require(close(max_asymmetric_difference, manifest["max_asymmetric_torque_difference_nm"]), "Asymmetric counterexample differs from manifest")
    require(max_asymmetric_difference > 0, "Asymmetric counterexample no longer distinguishes the configurations")
    faults = [row for row in original_focus if row["fault_requested"]]
    require(bool(faults), "Expected stale-sensor counterexample is absent")
    require(close(faults[0]["time_s"], manifest["first_fault_s"]), "First fault time differs from manifest")
    require(close(original_focus[-1]["tau_actual_nm"], manifest["final_residual_torque_nm"]), "Residual torque differs from manifest")
    require(abs(original_focus[-1]["tau_actual_nm"]) > 1e-6, "Residual torque counterexample has become zero")

    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    require(ffprobe is not None and ffmpeg is not None, "ffprobe and ffmpeg must both be installed")
    probe = run_checked([
        ffprobe, "-v", "error", "-select_streams", "v", "-count_frames",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate,avg_frame_rate,nb_read_frames,duration",
        "-of", "json", str(root / "demo.mp4"),
    ])
    streams = json.loads(probe["stdout"])["streams"]
    require(len(streams) == 1, "Exactly one video stream is required")
    video = streams[0]
    require(video["codec_name"] == "h264", "Unexpected video codec")
    require((video["width"], video["height"]) == (1280, 720), "Unexpected video dimensions")
    frame_count = int(video["nb_read_frames"])
    require(frame_count == samples == manifest["video_frames"], "Decoded frame count differs from CSV and manifest")
    fps = design.simulation["output_hz"]
    require(Fraction(video["r_frame_rate"]) == fps and Fraction(video["avg_frame_rate"]) == fps, "Video frame rate differs from configuration")
    require(abs(float(video["duration"]) - frame_count/fps) < 1e-5, "Video duration and frame count are inconsistent")
    decode = run_checked([
        ffmpeg, "-v", "error", "-xerror", "-i", str(root / "demo.mp4"),
        "-map", "0:v:0", "-an", "-f", "null", "-",
    ])
    return {
        "schema": "xl430-media-verification/1", "status": "passed",
        "source_dir": str(root), "sha_matches": observed_hashes,
        "csv_recomputed_rows": len(rows), "physical_fingers": [f.physical_id for f in fingers],
        "channels": len(counts), "samples_per_channel": samples,
        "max_mirror_torque_difference_nm": max_mirror_difference,
        "max_asymmetric_torque_difference_nm": max_asymmetric_difference,
        "residual_torque_nm": original_focus[-1]["tau_actual_nm"],
        "video": video, "subprocess_receipts": [probe, decode],
        "coverage": [
            "Version/hash consistency, every CSV field, physical IDs, original/mirrored channels",
            "ffprobe actually counts frames; ffmpeg decodes the entire video with errors fatal",
            "Single/pair/five variants and exchanged-motor behavior are covered by test_study.py",
            "Recomputation uses the same synthetic model, not independent physical measurements",
            "Visual readability is reviewed separately using generated PNG keyframes",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=Path(__file__).resolve().parent)
    arguments = parser.parse_args()
    try:
        result = verify(arguments.source_dir)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"schema": "xl430-media-verification/1", "status": "failed", "error": str(error)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
