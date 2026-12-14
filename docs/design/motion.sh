#!/usr/bin/env bash
# Linux with EGL, FFmpeg, fontconfig and Noto Sans CJK JP.
set -euo pipefail
base=docs/design
export MUJOCO_GL="${MUJOCO_GL:-egl}"
py=(uv run --no-project --with mujoco==3.3.7 --with pillow==11.3.0 python)
if [[ $# -gt 0 ]]; then
    exec "${py[@]}" "$base/demo.py" "$@"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"${py[@]}" "$base/demo.py" "$work/two" --fingers thumb ring --focus ring --fps 12
"${py[@]}" "$base/test_motion.py" "$base" "$work/two"
