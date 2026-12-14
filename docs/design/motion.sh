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
ffmpeg -v error -xerror -i "$base/mirror.mp4" -f null -
count=$(ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=nb_read_frames -of csv=p=0 "$base/mirror.mp4")
test "$count" = 336
echo 'Mirrored movie: 336 frames decoded'
