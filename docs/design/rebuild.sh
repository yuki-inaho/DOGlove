#!/usr/bin/env bash
# From the project root. Fail on the first unsuccessful verification.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
base=docs/design
uv run --no-project python "$base/test_model.py"
uv run --no-project --with mujoco==3.3.7 python "$base/check_fk.py"
lean "$base/Glove.lean"
if grep -En '\b(sorry|admit|axiom)\b' "$base/Glove.lean"; then exit 1; fi
uv run --no-project python skills/doglove-solidcraft/verify.py "$work/gauge"
for name in p14.step p18.step; do cmp "$work/gauge/$name" "$base/cad/$name"; done
xelatex -halt-on-error -output-directory="$work" "$base/model.tex" >"$work/tex.out" || {
    tail -30 "$work/tex.out"
    exit 1
}
if grep -E 'Missing character|Overfull' "$work/model.log"; then exit 1; fi
pdftotext "$work/model.pdf" "$work/new.txt"
pdftotext "$base/model.pdf" "$work/committed.txt"
cmp "$work/new.txt" "$work/committed.txt"
uv run --no-project --with sphinx --with myst-parser --with furo sphinx-build -q -W -b html docs "$work/html"
test -s "$work/html/design/README.html"
echo 'STEP bytes, PDF text and Sphinx build verified'
