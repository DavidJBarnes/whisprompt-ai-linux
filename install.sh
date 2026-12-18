#!/bin/sh
# Install the WhisPrompt Linux daemon for the current user (Fedora / any systemd + PipeWire distro).
set -e
DIR=$(cd "$(dirname "$0")" && pwd)

echo "==> Python 3.12 virtualenv (faster-whisper's PyAV has no wheels for newer Pythons yet)"
if command -v uv >/dev/null; then
    uv venv -q -p 3.12 "$DIR/.venv"
    VIRTUAL_ENV="$DIR/.venv" uv pip install -q -r "$DIR/requirements.txt"
else
    python3.12 -m venv "$DIR/.venv"
    "$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
fi

echo "==> udev rules (needs root): hidraw access to the dongle + uinput for typing"
sudo install -m 644 "$DIR/deploy/70-whisprompt.rules" "$DIR/deploy/71-uinput-uaccess.rules" /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw
sudo udevadm trigger --subsystem-match=input
sudo udevadm trigger --name-match=uinput

echo "==> systemd user service"
mkdir -p ~/.config/systemd/user
sed "s#@DIR@#$DIR#g" "$DIR/deploy/whisprompt.service" > ~/.config/systemd/user/whisprompt.service
systemctl --user daemon-reload
systemctl --user enable --now whisprompt.service

echo "==> done. Logs: journalctl --user -u whisprompt -f"
