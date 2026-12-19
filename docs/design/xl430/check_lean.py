"""Run the three real Lean specifications and the retained observation mutation.

This is an offline verification helper, not a hardware test or a Lean parser.
The compiler result is authoritative. The supplementary lexical check rejects
unfinished proofs and additional axiom declarations outside comments/strings.
The single negative control repeats the previously reviewed mistake: replacing
the measured SEA input angle by the motor angle. It must fail inside the two
named observation theorems, not merely fail for an unrelated compiler error.

Usage, from any directory:
    uv run --no-project python docs/design/xl430/check_lean.py --lean /path/to/lean

Only the negative control uses a temporary file; source files are never edited.
The default compiler contract is Lean 4.19.0. A version change must be explicit.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


SCHEMA = "doglove-lean-check/1"
DESIGN = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
SOURCE_NAMES = ("Glove.lean", "Mechanism.lean", "XL430.lean")
MUTATION_FROM = "def deflection (s : State) : Int := s.input - s.joint"
MUTATION_TO = "def deflection (s : State) : Int := s.motor - s.joint"
EXPECTED_FAILURES = (
    "terminal_readings_determine_torque",
    "slipping_limiter_requires_downstream_sensor",
)


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def source_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def visible_lean_code(source: str) -> str:
    """Mask nested Lean comments and quoted strings, preserving line positions.

    This scanner is intentionally supplementary to invoking Lean. It handles the
    comment/string forms used in these checked-in files, including escaped
    quotes. Unterminated input is rejected rather than silently ignored.
    """
    result = list(source)
    index = 0
    block_depth = 0
    in_string = False
    line_comment = False
    escaped = False

    def mask(position: int) -> None:
        if source[position] != "\n":
            result[position] = " "

    while index < len(source):
        current = source[index]
        pair = source[index:index + 2]
        if line_comment:
            mask(index)
            if current == "\n":
                line_comment = False
            index += 1
        elif block_depth:
            if pair in ("/-", "-/"):
                block_depth += 1 if pair == "/-" else -1
                mask(index)
                mask(index + 1)
                index += 2
            else:
                mask(index)
                index += 1
        elif in_string:
            mask(index)
            if escaped:
                escaped = False
            elif current == "\\":
                escaped = True
            elif current == '"':
                in_string = False
            index += 1
        elif pair == "--":
            line_comment = True
            mask(index)
            mask(index + 1)
            index += 2
        elif pair == "/-":
            block_depth = 1
            mask(index)
            mask(index + 1)
            index += 2
        elif current == '"':
            in_string = True
            mask(index)
            index += 1
        else:
            index += 1
    if block_depth or in_string:
        raise ValueError("Unterminated Lean comment or string")
    return "".join(result)


def forbidden_tokens(source: str) -> list[dict]:
    code = visible_lean_code(source)
    return [
        {"token": match.group(), "line": code.count("\n", 0, match.start()) + 1}
        for match in re.finditer(r"\b(?:sorry|admit|axiom)\b", code)
    ]


def theorem_span(source: str, name: str) -> tuple[int, int]:
    """Locate a named top-level theorem in this specification's source layout."""
    code = visible_lean_code(source)
    declarations = list(re.finditer(
        r"(?m)^(?:theorem|def|example|structure|inductive|abbrev|namespace|end|#)\b[^\n]*",
        code,
    ))
    matching = [
        (index, match) for index, match in enumerate(declarations)
        if re.match(r"theorem\s+" + re.escape(name) + r"\b", match.group())
    ]
    if len(matching) != 1:
        raise ValueError(f"Expected one named theorem {name}, found {len(matching)}")
    index, match = matching[0]
    next_start = declarations[index + 1].start() if index + 1 < len(declarations) else len(code)
    first = code.count("\n", 0, match.start()) + 1
    last = code.count("\n", 0, next_start)
    return first, last


def readable_output(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def invoke(argv: list[str], timeout: int) -> dict:
    start = time.monotonic()
    try:
        completed = subprocess.run(
            argv, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False,
        )
        return {
            "argv": argv,
            "exit_code": completed.returncode,
            "timed_out": False,
            "elapsed_s": round(time.monotonic() - start, 6),
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except subprocess.TimeoutExpired as error:
        return {
            "argv": argv,
            "exit_code": None,
            "timed_out": True,
            "elapsed_s": round(time.monotonic() - start, 6),
            "stdout": readable_output(error.stdout),
            "stderr": readable_output(error.stderr),
        }


def resolve_compiler(requested: str) -> Path:
    discovered = shutil.which(requested)
    if discovered is None:
        raise ValueError(f"Lean executable not found or not executable: {requested}")
    path = Path(discovered).resolve()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"Lean executable is not an executable file: {path}")
    return path


def run_checks(lean: Path, timeout: int, expected_version: str, report: dict) -> None:
    version = invoke([str(lean), "--version"], timeout)
    report["compiler"] = version
    found = re.search(r"Lean \(version ([^,\s]+)", version["stdout"])
    actual = found.group(1) if found else None
    version["actual_version"] = actual
    version["expected_version"] = expected_version
    if version["exit_code"] != 0 or version["timed_out"] or actual != expected_version:
        raise ValueError("Compiler version check failed; no proof was accepted")

    sources: dict[str, str] = {}
    original_bytes: dict[str, bytes] = {}
    positives = []
    report["positive_checks"] = positives
    for name in SOURCE_NAMES:
        path = DESIGN / name
        data = path.read_bytes()
        source = data.decode("utf-8")
        original_bytes[name] = data
        sources[name] = source
        forbidden = forbidden_tokens(source)
        check = {
            "file": str(path.relative_to(ROOT)),
            "sha256": source_hash(data),
            "forbidden_tokens": forbidden,
        }
        positives.append(check)
        if forbidden:
            check["accepted"] = False
            check["executed"] = False
            continue
        result = invoke([str(lean), str(path)], timeout)
        compiler_reports_unfinished = bool(re.search(
            r"sorryAx|declaration uses ['\"]sorry['\"]", result["stdout"] + result["stderr"],
        ))
        check.update(result)
        check["executed"] = True
        check["unfinished_proof_diagnostic"] = compiler_reports_unfinished
        check["accepted"] = (
            result["exit_code"] == 0 and not result["timed_out"] and not compiler_reports_unfinished
        )
    if not all(check["accepted"] for check in positives):
        raise ValueError("At least one checked-in Lean specification was not accepted")

    source = sources["XL430.lean"]
    occurrences = source.count(MUTATION_FROM)
    if occurrences != 1:
        raise ValueError(f"Observation mutation must replace exactly one occurrence, found {occurrences}")
    mutated = source.replace(MUTATION_FROM, MUTATION_TO, 1)
    if mutated == source or MUTATION_FROM in mutated:
        raise ValueError("Observation mutation did not change the intended definition")
    spans = {name: theorem_span(mutated, name) for name in EXPECTED_FAILURES}
    with tempfile.TemporaryDirectory(prefix="doglove-lean-negative-") as directory:
        path = Path(directory) / "WrongMotorObservation.lean"
        path.write_text(mutated, encoding="utf-8")
        result = invoke([str(lean), str(path)], timeout)
        diagnostics = []
        pattern = re.compile(re.escape(str(path)) + r":(\d+):(\d+): error:([^\n]*)")
        for match in pattern.finditer(result["stdout"] + result["stderr"]):
            diagnostics.append({
                "line": int(match.group(1)), "column": int(match.group(2)),
                "message": match.group(3).strip(),
            })
        targets = [
            {"theorem": name, "span": list(span),
             "error_in_theorem": any(span[0] <= d["line"] <= span[1] for d in diagnostics)}
            for name, span in spans.items()
        ]
        negative = {
            "id": "motor_encoder_mistaken_for_distal_spring_input",
            "original_sha256": source_hash(original_bytes["XL430.lean"]),
            "mutated_sha256": source_hash(mutated.encode("utf-8")),
            "replacement_count": occurrences,
            "replace_from": MUTATION_FROM,
            "replace_to": MUTATION_TO,
            "expected_result": "nonzero compiler exit with errors in both named observation theorems",
            "targets": targets,
            "diagnostics": diagnostics,
            **result,
        }
        negative["accepted"] = (
            result["exit_code"] is not None and result["exit_code"] > 0
            and not result["timed_out"]
            and all(target["error_in_theorem"] for target in targets)
        )
        report["negative_control"] = negative
        if not negative["accepted"]:
            raise ValueError("The observation mutation did not fail in the required theorems")

    unchanged = {name: (DESIGN / name).read_bytes() == data for name, data in original_bytes.items()}
    report["sources_unchanged"] = unchanged
    if not all(unchanged.values()):
        raise ValueError("Checked-in source changed during verification; rerun on a fixed revision")
    report["all_pass"] = True


def main() -> int:
    report = {
        "schema": SCHEMA,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "all_pass": False,
        "scope": "formal specifications and one retained mutation; not a hardware or stability test",
    }
    try:
        parser = JsonArgumentParser(description=__doc__)
        parser.add_argument("--lean", required=True, help="Executable path or explicit executable name")
        parser.add_argument("--expected-version", default="4.19.0")
        parser.add_argument("--timeout", type=int, default=30, help="Seconds allowed per compiler invocation")
        arguments = parser.parse_args()
        if arguments.timeout <= 0:
            raise ValueError("--timeout must be positive")
        run_checks(resolve_compiler(arguments.lean), arguments.timeout, arguments.expected_version, report)
    except (ValueError, OSError, UnicodeError) as error:
        report["error"] = str(error)
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
