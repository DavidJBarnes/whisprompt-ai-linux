# WhisPrompt dongle protocol notes (from capture1.log, 2026-12-18)

USB 303a:8001 "WhisPrompt", serial DONGLE-<mac>. Boots ~1 s as Espressif 303a:1001 first.
Interfaces: 0-1 CDC serial (OTA) | 2 HID | 3-4 UAC1 mic, 16 kHz S16_LE stereo (L==R).

## HID (one interface, report IDs)
- 1 keyboard (boot layout). On button down/up the dongle sends an EMPTY report:
  key bindings appear to be stored on the dongle and are currently empty.
- 2 mouse: `02 btn x16 y16 wheel pan`. Touchpad = relative X/Y at 50 Hz, tap = btn1.
  Wheel = ±5 per detent (0x05 / 0xfb).
- 3 vendor, 18 B (in/out/feature). Unsolicited status about once a second:
  `03 02 <type> 05 01 00 00 00 <len> 00 <payload…>`
  - type 01, len 1: `01` (link alive?)
  - type 08, len 9: `<state 00|03> <0x5d=93 battery%?> 00 <u32 LE tick, 20 ms> <u16 ?>`
  - type 09, len 9: `<connected 00|01> <u8 ?> <u8 slowly rising> <u32 LE tick> <u16 ?>`
- 4 vendor, 12 B input = gesture events:
  `04 02 <ctrl> <kind> <seq u32 LE> <t_ms u32 LE> 00`
  - kind 01 click, 02 double-click, 03 down (hold start), 04 up, 05 touch/wake
    (0.4–0.6 s before the press; the mic opens at this point)
  - ctrl 0..3. ctrl 2 = the button David uses for voice

## Mic
Digital silence (exact zeros) until the first touch/press. It opens at kind 05 with no host command,
then stays live (noise floor ~5 rms). The first ~1 s carries a loud transient. faster-whisper small.en
transcribed voice.wav perfectly: "This is a test. I'm pushing, holding, speaking, and then letting go." 

## Controls (confirmed by David, 2026-12-18)
- ctrl 2 = speech button (hold to talk)
- ctrl 1 = index-finger button (click = Enter in wpd.py)
- ctrl 3 = hold + wheel = app switcher (captures/push-scroll.log)
- ctrl 0 = not assigned yet

## Daemon
wpd.py runs as the systemd user service `whisprompt.service`. Live preview uses base.en (~0.4 s per pass);
on release small.en does a final pass and edits the preview in place. Typing goes through /dev/uinput
(udev rule /etc/udev/rules.d/71-uinput-uaccess.rules); hidraw access comes from 70-whisprompt.rules.
Mic capture goes through parec on the dongle's PipeWire node, never the default source.
