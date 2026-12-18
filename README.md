# whisprompt-ai-linux

Linux support for the **WhisPrompt "Scepter"** handheld AI input device and its USB dongle.
The vendor only ships a macOS app. This project makes the device work on Fedora (GNOME, Wayland)
with a small Python daemon:

- **Hold the speech button and talk.** Text is typed live at your cursor while you speak, then
  corrected when you let go.
- **Click the index-finger button** to press Enter.
- **Hold the switch button and scroll** to move through GNOME's app switcher (Alt+Tab).
- The touchpad and scroll wheel work as a normal mouse without any software.

Everything runs locally: speech recognition is [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
on the CPU, and nothing goes to the cloud.

> Unofficial and not affiliated with the device's maker. The protocol notes come from observing the
> device's USB traffic on a machine I own, for interoperability. No vendor code or firmware is included.

---

## How it works

The dongle (USB `303a:8001`, an ESP32) is a composite USB device. Most of it is standard hardware
that Linux already supports:

| USB interface | What it is | Used for |
|---|---|---|
| 0–1 CDC serial | `/dev/ttyACM*` | Firmware updates only (not used here) |
| 2 HID report 1 | Boot keyboard | Dongle-side key bindings (empty by default) |
| 2 HID report 2 | Mouse: 5 buttons, 16-bit X/Y, wheel, pan | Touchpad and wheel, handled by the kernel |
| 2 HID report 3 | Vendor `0xFF00`, 18 bytes in/out/feature | Status heartbeat; command channel (not decoded yet) |
| 2 HID report 4 | Vendor `0xFF00`, 12 bytes in | **Button events**: what the daemon listens to |
| 3–4 USB Audio | Microphone, 16 kHz S16LE stereo | **Dictation audio** |

`wpd.py` connects those pieces:

```
 Scepter ──radio──▶ dongle ──hidraw (report 4)──▶ button events ─┐
                       └────USB audio──▶ PipeWire ──▶ parec ──▶ ring buffer
                                                                 │
             hold ctrl 2 ──▶ base.en every 0.5 s (live preview) ─┤
          release ctrl 2 ──▶ small.en on the whole hold (final) ──┤
                                                                 ▼
                                   /dev/uinput virtual keyboard ──▶ text at the cursor
```

- **Live preview:** while the button is held, the audio so far is transcribed with `base.en`
  about twice a second (around 0.4 s per pass on a laptop CPU) and typed.
- **Final pass:** on release, `small.en` transcribes the whole hold. Only the part of the text
  that differs is backspaced and retyped, so the screen ends up with the accurate version.
- **Pre-roll:** the dongle's mic opens when your finger *touches* the button, about 0.4 s before
  the press registers. The daemon keeps a ring buffer, so your first word isn't cut off.
- **App switcher:** while ctrl 3 is held, the dongle's evdev mouse is grabbed (`EVIOCGRAB`)
  so the wheel doesn't scroll the window underneath. Unhandled, it would also make GNOME's
  switcher jump 5 apps per notch, because the device reports 5 wheel steps per notch. The wheel
  is read from hidraw instead, and each notch becomes one Tab (or Shift+Tab) while a virtual
  Alt is held. The pointer freezes while the button is held.
- **Silence filter:** a hold with no speech (RMS below `--min-rms`) types nothing. This stops
  Whisper's habit of inventing "Thanks for watching!" from silence.

See [PROTOCOL.md](PROTOCOL.md) for the decoded report formats, and [`captures/`](captures) for the
raw traces they were decoded from.

---

## Requirements

- A Linux desktop with **systemd** and **PipeWire** (tested on Fedora 45, GNOME on Wayland)
- **Python 3.12.** faster-whisper depends on PyAV, which has no wheels for newer Pythons yet.
  [`uv`](https://github.com/astral-sh/uv) fetches 3.12 for you if needed.
- `python3-devel` (or `python3.12-devel`) so `evdev` can build
- About 1 GB of disk for the two Whisper models, downloaded on first run

```sh
sudo dnf install python3.12-devel pulseaudio-utils   # pulseaudio-utils provides parec
```

## Install

```sh
git clone git@github.com:DavidJBarnes/whisprompt-ai-linux.git
cd whisprompt-ai-linux
./install.sh
```

`install.sh` does the following:

1. Creates `.venv` (Python 3.12) and installs `requirements.txt`.
2. Installs two udev rules (this step uses `sudo`):
   - `70-whisprompt.rules` gives your login session access to the dongle's own `hidraw` and
     input (mouse/keyboard) nodes. The input nodes are needed to grab its mouse during app switching.
   - `71-uinput-uaccess.rules` gives your login session access to `/dev/uinput`, so the daemon
     can type. **Security note:** any program running as you can then create virtual input
     devices. That's normal for tools like `ydotool` on a single-user machine. To undo it, delete
     the rule.
3. Installs and starts the `whisprompt` **systemd user service**, which starts at login and
   restarts on failure.

Plug in the dongle, turn on the Scepter, and hold the speech button.

## Usage

| Control | Action |
|---|---|
| Speech button (ctrl 2), hold | Dictate. Text appears live and is corrected on release |
| Index-finger button (ctrl 1), click | Enter. Waits for pending dictation to finish typing first |
| Touchpad | Mouse pointer; tap = left click |
| Wheel | Scroll |
| ctrl 3, hold + scroll | App switcher: wheel down = next app, up = previous, release = switch |
| ctrl 0 | Not assigned yet |

### Service

```sh
journalctl --user -u whisprompt -f        # live log: events and transcripts
systemctl --user restart whisprompt       # after changing options
systemctl --user stop whisprompt          # stop it (e.g. to run it by hand)
```

### Running by hand

```sh
systemctl --user stop whisprompt          # only one process can own the device cleanly
.venv/bin/python wpd.py -v
```

| Option | Default | Meaning |
|---|---|---|
| `--button N` | `2` | Control that triggers dictation |
| `--enter-button N` | `1` | Control whose click presses Enter |
| `--switch-button N` | `3` | Control that, held while scrolling, switches apps |
| `--model NAME` | `small.en` | Final-pass Whisper model (`medium.en` is more accurate but slower) |
| `--preview-model NAME` | `base.en` | Live-preview model (`tiny.en` is faster but rougher) |
| `--min-rms X` | `150` | Holds quieter than this are treated as silence |
| `--out auto\|type\|clip` | `auto` | Type via uinput, or copy to the clipboard and show a notification |
| `-v` | off | Log every button event |

To make options permanent, edit `ExecStart` in `~/.config/systemd/user/whisprompt.service`, then
run `systemctl --user daemon-reload && systemctl --user restart whisprompt`.

---

## Troubleshooting

**My other voice input (e.g. hold-space dictation) went silent after plugging in the dongle.**
PipeWire usually makes a newly plugged USB mic the default source. The WhisPrompt mic sends pure
digital silence unless your finger is on the Scepter's button. Set your real mic back as default:

```sh
wpctl status            # find the ID of your laptop mic under "Sources"
wpctl set-default <ID>
```

The daemon never uses or changes the default source. It records from the dongle's PipeWire node
by name.

**Nothing types, but the log shows transcripts.** Check that `/dev/uinput` is accessible
(`getfacl /dev/uinput` should list your user). Log out and back in after installing the udev rule.

**`WhisPrompt dongle not found`.** Run `lsusb | grep 303a`. The dongle appears as `303a:1001`
(Espressif) for about a second while it boots, then as `303a:8001 WhisPrompt`. systemd retries
every 3 s, so the daemon picks it up once it's plugged in.

**Recording sounds like noise or comes out as gibberish.** Don't record with `pw-record` to stdout:
it writes big-endian Sun `.snd`, not raw PCM. The daemon uses `parec --raw` for this reason.

**Never open the mic with `arecord -D hw:`/`plughw:`.** Opening the ALSA device directly locks it
away from PipeWire and every other app.

---

## Protocol tools

```sh
tools/hidcap.py                 # dump every HID report from the dongle, timestamped
tools/cap_av.sh <name> [secs]   # record HID reports + mic together into captures/
```

Gesture event format (report 4), from [PROTOCOL.md](PROTOCOL.md):

```
04 02 <ctrl> <kind> <seq u32 LE> <t_ms u32 LE> 00
kind: 01 click · 02 double-click · 03 down · 04 up · 05 touch (mic opens)
```

## Roadmap

- [x] Hold + scroll to switch applications
- [ ] Assign ctrl 0 (Escape, cancel dictation, ...)
- [ ] Decode the report-3 command channel: vibration feedback, backlight, battery level
- [ ] Approve Claude Code permission prompts from the device (Claude Code hook → daemon)
- [ ] Unicode text injection (currently plain ASCII on a US layout)
- [ ] GPU (CUDA/Vulkan) Whisper backend option

## Layout

```
wpd.py                 the daemon
install.sh             venv + udev rules + systemd user service
requirements.txt
deploy/                udev rules and the systemd unit template
tools/                 HID/audio capture helpers for protocol work
captures/              raw HID traces used to decode the protocol
PROTOCOL.md            decoded report formats and findings
```
