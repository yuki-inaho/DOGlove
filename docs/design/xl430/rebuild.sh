#!/usr/bin/env bash
# Verify the complete offline design, or explicitly regenerate tracked products.
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage: bash docs/design/xl430/rebuild.sh [options]
  --lean PATH          Lean 4.19.0 executable (default: lean on PATH)
  --solidcraft PATH    SolidCraft 0.64.0 CLI (default: solidcraft-cli on PATH)
  --out DIRECTORY      New directory for retained logs and regenerated CAD
  --regenerate         Rebuild the tracked figures, movie, CAD and model.pdf
  --help               Show this text

Default mode verifies the saved outputs and independently regenerates CAD/PDF.
--regenerate writes the design outputs in this checkout; commit any earlier
edits first. It does not operate a motor or upload anything. The script uses
uv, ffmpeg/ffprobe, XeLaTeX, Poppler and Noto CJK fonts. The Python plotting and
documentation dependencies below are pinned. No fallback CAD engine is used.
USAGE
}

lean_bin=lean
cad_bin=solidcraft-cli
out_dir=
regenerate=0
while (($#)); do
    case "$1" in
        --lean|--solidcraft|--out)
            if (($# < 2)) || [[ -z "$2" ]]; then usage >&2; exit 2; fi
            case "$1" in
                --lean) lean_bin=$2 ;;
                --solidcraft) cad_bin=$2 ;;
                --out) out_dir=$2 ;;
            esac
            shift 2 ;;
        --regenerate) regenerate=1; shift ;;
        --help) usage; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
cd "$repo_root"
for executable in uv ffmpeg ffprobe xelatex pdftotext pdftoppm pdfinfo "$lean_bin" "$cad_bin"; do
    if ! command -v "$executable" >/dev/null 2>&1; then
        printf 'Required executable not found: %s\n' "$executable" >&2
        exit 2
    fi
done
lean_bin=$(command -v "$lean_bin")
cad_bin=$(command -v "$cad_bin")
if [[ -z "$out_dir" ]]; then
    out_dir=$(mktemp -d -t doglove-xl430.XXXXXXXX)
else
    if [[ -e "$out_dir" ]]; then
        printf 'Output already exists: %s\n' "$out_dir" >&2
        exit 2
    fi
    mkdir -p "$out_dir"
fi
out_dir=$(cd "$out_dir" && pwd)
base=docs/design/xl430
printf 'Verification directory: %s\n' "$out_dir"
trap 'rc=$?; if ((rc)); then printf "Failed (exit %s); retained logs: %s\n" "$rc" "$out_dir" >&2; fi' EXIT

uv run --no-project python -m unittest discover -s "$base" -p 'test_*.py' -v \
    >"$out_dir/numerical.stdout.log" 2>"$out_dir/numerical.stderr.log"
uv run --no-project python -m unittest discover -s "$base/cad" -p 'test_config_contract.py' -v \
    >"$out_dir/cad-contract.stdout.log" 2>"$out_dir/cad-contract.stderr.log"
uv run --no-project python "$base/check_lean.py" --lean "$lean_bin" \
    >"$out_dir/lean.json"
uv run --no-project python "$base/cad/build_cad.py" --cli "$cad_bin" --out "$out_dir/cad" \
    >"$out_dir/cad.stdout.log" 2>"$out_dir/cad.stderr.log"

if ((regenerate)); then
    uv run --no-project --with numpy==2.3.5 --with matplotlib==3.10.8 --with Pillow==13.0.0 \
        python "$base/generate.py" >"$out_dir/generation.stdout.log" 2>"$out_dir/generation.stderr.log"
    uv run --no-project python - "$out_dir" "$base" <<'PY'
from pathlib import Path
import shutil
import sys
output, base = map(Path, sys.argv[1:])
destination = base / "cad" / "generated"
if destination.exists():
    shutil.move(str(destination), str(output / "previous-cad"))
shutil.copytree(output / "cad", destination)
PY
fi
uv run --no-project python "$base/check_media.py" --source-dir "$base" \
    >"$out_dir/media.json"
doc_args=(--out "$out_dir/docs")
if ((regenerate)); then doc_args+=(--write-pdf); fi
uv run --no-project python "$base/check_docs.py" "${doc_args[@]}" >"$out_dir/docs.stdout.log"
printf 'Numerical, Lean, CAD, media and documents passed. Logs: %s\n' "$out_dir"
