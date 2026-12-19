"""Build and verify the 18-page design PDF and the Sphinx documentation.

Only Python's standard library is required by this checker. External tools are
XeLaTeX, kpsewhich, pdfinfo, pdftotext, pdftoppm, and uv. Sphinx dependencies are
version-pinned in the recorded command. Run from any working directory:

    uv run --no-project python docs/design/xl430/check_docs.py --out /tmp/docs-check

The output directory must not exist. Without --write-pdf, the rebuilt PDF must
have exactly the same extracted text and all 85-dpi page PNGs as model.pdf.
With --write-pdf, model.pdf is replaced atomically only after every check passes.
HTML validates the source tree before that replacement; rerun without the flag
when HTML containing the newly published PDF is required. Byte-identical PDFs
are not required because PDF metadata may differ. PNG and text equality are.

Failures after creating the output directory retain verification.json and logs.
An existing output directory is never modified, including to write a failure
report; that refusal is reported as JSON on standard output instead.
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
import struct
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / "docs"
DESIGN = DOCS / "design"
EXPECTED_PAGES = 18
RENDER_DPI = 85
SOURCE_SUFFIXES = {
    ".md", ".rst", ".tex", ".py", ".css", ".png", ".jpg", ".jpeg", ".svg", ".pdf",
}
TEX_DIAGNOSTICS = (
    ("missing_character", re.compile(r"Missing character:", re.I)),
    ("overfull_box", re.compile(r"Overfull\s+\\[hv]box", re.I)),
    ("tex_error", re.compile(
        r"^\s*!|(?:LaTeX|Package\s+\S+|Class\s+\S+)\s+Error:|"
        r"Fatal error|Emergency stop|TeX capacity exceeded|Undefined control sequence",
        re.I,
    )),
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def decoded(value: str | bytes | None) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


class Runner:
    """Record commands and complete output before accepting their return codes."""

    def __init__(self, output: Path, report: dict, timeout: int):
        self.output = output
        self.report = report
        self.timeout = timeout
        (output / "logs").mkdir()

    def run(self, label: str, argv: list[str], *, cwd: Path = ROOT,
            environment: dict[str, str] | None = None, check: bool = True) -> dict:
        overrides = environment or {}
        record = {
            "label": label, "argv": argv, "cwd": str(cwd),
            "environment_overrides": overrides, "started_at": utc_now(),
            "exit_code": None, "timed_out": False,
        }
        self.report["commands"].append(record)
        prefix = f"{len(self.report['commands']):02d}-{label}"
        stdout_path = self.output / "logs" / f"{prefix}.stdout.txt"
        stderr_path = self.output / "logs" / f"{prefix}.stderr.txt"
        started = time.monotonic()
        stdout = stderr = ""
        launch_error = None
        try:
            completed = subprocess.run(
                argv, cwd=cwd, env={**os.environ, **overrides}, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=self.timeout,
                check=False,
            )
            record["exit_code"] = completed.returncode
            stdout, stderr = completed.stdout, completed.stderr
        except subprocess.TimeoutExpired as error:
            record["timed_out"] = True
            stdout, stderr = decoded(error.stdout), decoded(error.stderr)
        except OSError as error:
            launch_error = str(error)
            record["launch_error"] = launch_error
            stderr = launch_error
        finally:
            record["elapsed_s"] = round(time.monotonic() - started, 6)
            stdout_path.write_text(stdout, encoding="utf-8")
            stderr_path.write_text(stderr, encoding="utf-8")
            record["stdout_log"] = str(stdout_path.relative_to(self.output))
            record["stderr_log"] = str(stderr_path.relative_to(self.output))
            record["stdout_sha256"] = sha256(stdout_path)
            record["stderr_sha256"] = sha256(stderr_path)
        if launch_error or record["timed_out"]:
            raise ValueError(f"{label}: {launch_error or 'command timed out'}")
        if check and record["exit_code"] != 0:
            raise ValueError(f"{label}: command exited {record['exit_code']}; see {record['stderr_log']}")
        return {**record, "stdout": stdout, "stderr": stderr}


def source_manifest(output: Path) -> dict[str, str]:
    """Detect source/assets changing during a check, excluding build outputs."""
    manifest = {}
    for path in sorted(DOCS.rglob("*")):
        relative = path.relative_to(DOCS)
        if (not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES
                or "_build" in relative.parts or "__pycache__" in relative.parts
                or output == path or output in path.parents):
            continue
        manifest[str(path.relative_to(ROOT))] = sha256(path)
    return manifest


def choose_tex(runner: Runner, report: dict) -> tuple[dict[str, str], Path]:
    probes = {}
    for name in ("xelatex.fmt", "fontspec.sty"):
        probes[name] = runner.run(
            "probe-" + name.replace(".", "-"), ["kpsewhich", name], check=False,
        )
    available = all(
        result["exit_code"] == 0 and Path(result["stdout"].strip()).is_file()
        for result in probes.values()
    )
    report["tex_environment"] = {
        "normal_probe_paths": {name: result["stdout"].strip() for name, result in probes.items()},
        "normal_probe_exit_codes": {name: result["exit_code"] for name, result in probes.items()},
        "fallback_used": not available,
    }
    if available:
        fmt = Path(probes["xelatex.fmt"]["stdout"].strip()).resolve()
        report["tex_environment"]["format"] = str(fmt)
        return {}, fmt

    roots = (Path("/usr/share/texmf"), Path("/usr/share/texlive/texmf-dist"))
    fontconfig = Path("/etc/fonts/fonts.conf")
    require(all(path.is_dir() for path in roots) and fontconfig.is_file(),
            "Normal TeX discovery failed and the explicitly supported fallback tree is absent")
    overrides = {
        "TEXMF": "{/usr/share/texmf,/usr/share/texlive/texmf-dist}",
        "FONTCONFIG_FILE": str(fontconfig),
    }
    formats = runner.output / "formats"
    formats.mkdir()
    report["tex_environment"].update({
        "reason": "Normal format/package discovery failed; the two known distribution trees exist",
        "environment_overrides": overrides,
        "scope": "XeLaTeX subprocesses only; no HOME or system configuration changes",
    })
    runner.run("build-xelatex-format", [
        "xelatex", "-ini", "-etex", "-jobname=xelatex", "-interaction=nonstopmode",
        f"-output-directory={formats}", "xelatex.ini",
    ], cwd=DESIGN, environment=overrides)
    fmt = formats / "xelatex.fmt"
    require(fmt.is_file() and fmt.stat().st_size > 0, "Format generation did not create xelatex.fmt")
    report["tex_environment"].update({"format": str(fmt), "format_sha256": sha256(fmt)})
    return overrides, fmt


def tex_diagnostics(text: str, *, final_pass: bool) -> list[dict]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for kind, pattern in TEX_DIAGNOSTICS:
            if pattern.search(line):
                found.append({"kind": kind, "line": number, "text": line})
        if final_pass and re.search(
            r"There were undefined (?:references|citations)|Label\(s\) may have changed", line,
        ):
            found.append({"kind": "unresolved_after_second_pass", "line": number, "text": line})
    return found


def build_pdf(runner: Runner, report: dict) -> Path:
    environment, fmt = choose_tex(runner, report)
    passes = []
    report["latex_passes"] = passes
    for number in (1, 2):
        result = runner.run(f"xelatex-pass-{number}", [
            "xelatex", f"-fmt={fmt}", "-interaction=nonstopmode", "-halt-on-error",
            f"-output-directory={runner.output}", "model.tex",
        ], cwd=DESIGN, environment=environment, check=False)
        log = runner.output / "model.log"
        require(log.is_file(), f"XeLaTeX pass {number} did not create model.log")
        retained = runner.output / "logs" / f"xelatex-pass-{number}.log"
        shutil.copyfile(log, retained)
        issues = tex_diagnostics(
            result["stdout"] + "\n" + result["stderr"] + "\n" + log.read_text(encoding="utf-8", errors="replace"),
            final_pass=number == 2,
        )
        passes.append({"pass": number, "exit_code": result["exit_code"],
                       "log": str(retained.relative_to(runner.output)), "log_sha256": sha256(retained),
                       "diagnostics": issues})
        require(result["exit_code"] == 0, f"XeLaTeX pass {number} failed")
        require(not issues, f"XeLaTeX pass {number} contains rejected diagnostics")
    candidate = runner.output / "model.pdf"
    require(candidate.is_file() and candidate.read_bytes().startswith(b"%PDF-"),
            "XeLaTeX did not produce a PDF")
    return candidate


def extract_pdf(runner: Runner, pdf: Path, label: str, *, expected_pages: int | None) -> dict:
    destination = runner.output / label
    destination.mkdir()
    info = runner.run(f"{label}-pdfinfo", ["pdfinfo", str(pdf)])
    pages_match = re.search(r"^Pages:\s+(\d+)\s*$", info["stdout"], re.M)
    require(pages_match is not None, f"{label}: pdfinfo returned no page count")
    pages = int(pages_match.group(1))
    require(pages > 0, f"{label}: PDF is empty")
    if expected_pages is not None:
        require(pages == expected_pages, f"{label}: expected {expected_pages} PDF pages, found {pages}")
    text_path = destination / "text.txt"
    runner.run(f"{label}-pdftotext", ["pdftotext", "-layout", "-enc", "UTF-8", str(pdf), str(text_path)])
    require(text_path.is_file() and text_path.read_text(encoding="utf-8").strip(),
            f"{label}: text extraction is empty")
    runner.run(f"{label}-render-all-pages", [
        "pdftoppm", "-r", str(RENDER_DPI), "-png", str(pdf), str(destination / "page"),
    ])
    images = []
    for image in destination.glob("page-*.png"):
        match = re.fullmatch(r"page-(\d+)\.png", image.name)
        require(match is not None, f"{label}: unexpected image name {image.name}")
        data = image.read_bytes()
        require(len(data) > 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR",
                f"{label}: invalid PNG {image.name}")
        width, height = struct.unpack(">II", data[16:24])
        require(width > 0 and height > 0, f"{label}: empty PNG {image.name}")
        images.append({"page": int(match.group(1)), "path": str(image.relative_to(runner.output)),
                       "sha256": sha256(image), "width": width, "height": height})
    images.sort(key=lambda entry: entry["page"])
    require([entry["page"] for entry in images] == list(range(1, pages+1)),
            f"{label}: PNGs do not cover every PDF page exactly once")
    return {"pdf": str(pdf), "pdf_sha256": sha256(pdf), "pages": pages,
            "text": str(text_path.relative_to(runner.output)), "text_sha256": sha256(text_path),
            "render_dpi": RENDER_DPI, "images": images}


def compare_pdfs(candidate: dict, existing: dict) -> dict:
    old_images = {entry["page"]: entry for entry in existing["images"]}
    comparisons = []
    for entry in candidate["images"]:
        old = old_images.get(entry["page"])
        comparisons.append({"page": entry["page"], "equal": old is not None and (
            entry["sha256"], entry["width"], entry["height"]
        ) == (old["sha256"], old["width"], old["height"])})
    page_count_equal = candidate["pages"] == existing["pages"]
    text_equal = candidate["text_sha256"] == existing["text_sha256"]
    images_equal = page_count_equal and all(entry["equal"] for entry in comparisons)
    return {"pdf_bytes_equal": candidate["pdf_sha256"] == existing["pdf_sha256"],
            "page_count_equal": page_count_equal, "text_equal": text_equal,
            "all_page_pngs_equal": images_equal, "pages": comparisons,
            "accepted": text_equal and images_equal}


def replace_pdf(candidate: Path, target: Path, expected_previous_sha: str | None) -> None:
    """Do not overwrite a target changed by another worker during verification."""
    actual = sha256(target) if target.is_file() else None
    require(actual == expected_previous_sha, "Existing model.pdf changed during verification")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".model-", suffix=".pdf", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(candidate.read_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        if target.exists():
            shutil.copymode(target, temporary)
        else:
            temporary.chmod(0o644)
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def verify(output: Path, write_pdf: bool, timeout: int, report: dict) -> None:
    runner = Runner(output, report, timeout)
    sources = source_manifest(output)
    report["source_sha256"] = sources
    target = DESIGN / "model.pdf"
    original_sha = sha256(target) if target.is_file() else None
    report["existing_pdf_sha256"] = original_sha
    candidate = build_pdf(runner, report)
    report["candidate"] = extract_pdf(runner, candidate, "candidate", expected_pages=EXPECTED_PAGES)
    if target.is_file():
        report["existing"] = extract_pdf(runner, target, "existing", expected_pages=None)
        report["comparison"] = compare_pdfs(report["candidate"], report["existing"])
    else:
        report["comparison"] = {"accepted": False, "reason": "Existing model.pdf is absent"}
    if not write_pdf:
        require(report["comparison"]["accepted"],
                "Rebuilt PDF differs from existing text or all-page PNGs; see comparison")

    sphinx = runner.run("sphinx-strict-html", [
        "uv", "run", "--no-project", "--with", "sphinx==8.2.3",
        "--with", "myst-parser==4.0.1", "--with", "furo==2024.8.6",
        "sphinx-build", "-q", "-W", "-b", "html", "docs", str(output / "html"),
    ])
    require((output / "html" / "index.html").is_file(), "Sphinx produced no index.html")
    report["sphinx"] = {"exit_code": sphinx["exit_code"], "warnings_are_errors": True,
                        "html": "html", "pdf_at_build_sha256": original_sha}
    after = source_manifest(output)
    changed = [name for name in sorted(sources.keys() | after.keys()) if sources.get(name) != after.get(name)]
    report["sources_changed_during_check"] = changed
    require(not changed, "Documentation sources/assets changed during verification; rerun on a fixed revision")
    report["pdf_updated"] = False
    if write_pdf:
        replace_pdf(candidate, target, original_sha)
        report["pdf_updated"] = True
        report["published_pdf_sha256"] = sha256(target)
    report["status"] = "PASS"
    report["all_pass"] = True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New directory; existing paths are refused")
    parser.add_argument("--write-pdf", action="store_true", help="Update model.pdf only after every check passes")
    parser.add_argument("--timeout", type=int, default=300, help="Maximum seconds per external command")
    arguments = parser.parse_args()
    output = arguments.out.resolve()
    report = {"schema": "doglove-docs-verification/1", "status": "FAIL", "all_pass": False,
              "started_at": utc_now(), "repo_root": str(ROOT), "output": str(output),
              "write_pdf_requested": arguments.write_pdf, "commands": [],
              "scope": "Typesetting, all-page reproducibility, and strict documentation build; not physical validation"}
    created = False
    try:
        require(arguments.timeout > 0, "--timeout must be positive")
        output.mkdir(parents=True, exist_ok=False)
        created = True
        verify(output, arguments.write_pdf, arguments.timeout, report)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError) as error:
        report["error"] = str(error)
    finally:
        report["finished_at"] = utc_now()
        if created:
            try:
                (output / "verification.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                )
            except OSError as error:
                report["status"], report["all_pass"] = "FAIL", False
                report["report_write_error"] = str(error)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
