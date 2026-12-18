#!/bin/sh
# Record the dongle's HID reports and its mic together, for protocol work.
# Usage: tools/cap_av.sh <name> [seconds]  ->  captures/<name>.log + captures/<name>.wav
set -e
here=$(cd "$(dirname "$0")" && pwd)
out="$here/../captures"; mkdir -p "$out"
n=${1:-cap}; s=${2:-30}
node=$(pactl list short sources | awk '/WhisPrompt/ && !/monitor/ {print $2; exit}')
[ -n "$node" ] || { echo "WhisPrompt mic not found in PipeWire" >&2; exit 1; }
# parec through PipeWire: never lock the ALSA device away from other apps
timeout "$s" parec -d "$node" --format=s16le --rate=16000 --channels=2 --file-format=wav "$out/$n.wav" &
timeout "$s" python3 -u "$here/hidcap.py" > "$out/$n.log" 2>&1 || true
wait
echo "wrote $out/$n.log and $out/$n.wav"
