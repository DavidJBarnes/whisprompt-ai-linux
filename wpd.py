#!/usr/bin/env python3
"""WhisPrompt Linux daemon (prototype): hold the voice button, talk, release -> text.

Listens to the dongle's vendor HID events (report 4), keeps the dongle mic
streaming into a ring buffer, transcribes the held span with faster-whisper,
then types it (uinput, if writable) or puts it on the clipboard.
"""
import argparse, collections, glob, os, subprocess, sys, threading, time

import numpy as np

RATE, CH, BPS = 16000, 2, 2          # dongle mic: 16 kHz S16_LE stereo (L == R)
PREROLL_S = 0.4                       # mic opens on touch (kind 05), before the press
KIND = {1: 'click', 2: 'double', 3: 'down', 4: 'up', 5: 'touch'}


def find_hidraw():
    for d in glob.glob('/sys/class/hidraw/hidraw*'):
        if '303A:00008001' in open(f'{d}/device/uevent').read():
            return '/dev/' + os.path.basename(d)
    sys.exit('WhisPrompt dongle not found')


class Mic:
    """Continuous capture from the dongle into a timestamped ring buffer."""

    def __init__(self, seconds=120):
        self.chunks = collections.deque(maxlen=int(seconds * 50))  # 20 ms chunks
        # Go through PipeWire, targeting the dongle's node by name: never open the ALSA
        # hw device directly (that locks the mic away from everything else) and never
        # rely on the default source (that should stay the laptop mic).
        node = subprocess.run(
            "pactl list short sources | awk '/WhisPrompt/ && !/monitor/ {print $2; exit}'",
            shell=True, capture_output=True, text=True).stdout.strip()
        if not node:
            sys.exit('WhisPrompt mic not found in PipeWire')
        self.proc = subprocess.Popen(
            # parec, not pw-record: pw-record's stdout is big-endian Sun .snd, not raw PCM
            ['parec', '-d', node, '--format=s16le', f'--rate={RATE}', f'--channels={CH}',
             '--raw', '--latency-msec=20'],
            stdout=subprocess.PIPE)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        n = RATE * CH * BPS // 50
        while chunk := self.proc.stdout.read(n):
            self.chunks.append((time.monotonic(), chunk))

    def since(self, t0, t1):
        data = b''.join(c for t, c in list(self.chunks) if t0 <= t <= t1 + 0.05)
        n = len(data) // (CH * BPS) * CH * BPS
        a = np.frombuffer(data[:n], dtype=np.int16).reshape(-1, CH).astype(np.float32)
        return a.mean(axis=1) / 32768


class Output:
    def __init__(self, mode):
        self.ui = None
        if mode in ('auto', 'type') and os.access('/dev/uinput', os.W_OK):
            from evdev import UInput, ecodes as e
            self.e = e
            self.ui = UInput({e.EV_KEY: list(range(1, 249))}, name='whisprompt-typer')
        elif mode == 'type':
            sys.exit('/dev/uinput is not writable; use --out clip')

    def emit(self, text):
        if self.ui:
            self._type(text)
        else:
            subprocess.run(['wl-copy'], input=text.encode())
            subprocess.run(['notify-send', '-t', '3000', 'WhisPrompt (copied)', text])

    def key(self, code, times=1):
        if not self.ui:
            return
        for _ in range(times):
            self.ui.write(self.e.EV_KEY, code, 1); self.ui.write(self.e.EV_KEY, code, 0)
            self.ui.syn()
            time.sleep(0.004)

    def _type(self, text):
        e = self.e
        shifted = '~!@#$%^&*()_+{}|:"<>?'
        base = '`1234567890-=[]\\;\',./'
        names = {' ': 'SPACE', '\n': 'ENTER', '-': 'MINUS', '=': 'EQUAL', '[': 'LEFTBRACE',
                 ']': 'RIGHTBRACE', '\\': 'BACKSLASH', ';': 'SEMICOLON', "'": 'APOSTROPHE',
                 ',': 'COMMA', '.': 'DOT', '/': 'SLASH', '`': 'GRAVE'}
        for ch in text:
            shift = ch.isupper() or ch in shifted
            if ch in shifted:
                ch = base[shifted.index(ch)]
            key = names.get(ch, ch.upper())
            code = getattr(e, f'KEY_{key}', None)
            if code is None:
                continue
            if shift:
                self.ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
            self.ui.write(e.EV_KEY, code, 1); self.ui.write(e.EV_KEY, code, 0)
            if shift:
                self.ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
            self.ui.syn()
            time.sleep(0.004)


def typeable(text):
    """Only what _type can actually produce, so the on-screen length stays known."""
    ok = set(' \n-=[]\\;\',./`~!@#$%^&*()_+{}|:"<>?')
    return ''.join(c for c in text if (c.isascii() and c.isalnum()) or c in ok)


class Session(threading.Thread):
    """One hold: live preview while held, final pass on release, edits in place."""

    def __init__(self, mic, out, preview_model, final_model, t0, min_rms):
        super().__init__(daemon=True)
        self.mic, self.out, self.t0, self.min_rms = mic, out, t0, min_rms
        self.preview_model, self.final_model = preview_model, final_model
        self.released = threading.Event()
        self.t1 = None
        self.shown = ''

    def release(self):
        self.t1 = time.monotonic()
        self.released.set()

    def _asr(self, model, audio):
        if len(audio) < RATE * 0.3:
            return ''
        rms = float(np.sqrt(np.mean(audio ** 2))) * 32768
        if rms < self.min_rms:          # silence -> whisper invents "Thanks for watching!"
            return ''
        segs = model.transcribe(audio, language='en', vad_filter=True,
                                condition_on_previous_text=False)[0]
        return typeable(' '.join(s.text.strip() for s in segs).strip())

    def _show(self, target):
        """Edit what's on screen into target: backspace the differing tail, type the rest."""
        k = 0
        while k < min(len(self.shown), len(target)) and self.shown[k] == target[k]:
            k += 1
        if self.out.ui:
            self.out.key(self.out.e.KEY_BACKSPACE, len(self.shown) - k)
            self.out._type(target[k:])
        self.shown = target

    def run(self):
        while not self.released.wait(0.5):
            text = self._asr(self.preview_model, self.mic.since(self.t0, time.monotonic()))
            if text:
                self._show(text)
        time.sleep(0.15)                       # let the tail reach the buffer
        audio = self.mic.since(self.t0, self.t1)
        tic = time.monotonic()
        text = self._asr(self.final_model, audio)
        print(f'[{len(audio)/RATE:.1f}s audio, {time.monotonic()-tic:.1f}s final] {text!r}',
              flush=True)
        if self.out.ui:
            self._show(text + ' ' if text else '')
        elif text:
            self.out.emit(text + ' ')


class Switcher:
    """Hold a control + scroll = GNOME app switcher (Alt held, one Tab per wheel notch).

    The wheel also reaches the desktop as an ordinary mouse wheel (5 steps per notch), which
    would scroll the window underneath and make GNOME's switcher jump several apps per notch.
    So while the control is held, the dongle's evdev mouse is grabbed (EVIOCGRAB) and the
    wheel is read from hidraw instead.
    """

    def __init__(self, out):
        self.out, self.held, self.active, self.mouse = out, False, False, None
        for d in glob.glob('/sys/class/input/event*'):
            if open(f'{d}/device/name').read().strip().endswith('WhisPrompt Mouse'):
                try:
                    from evdev import InputDevice
                    self.mouse = InputDevice('/dev/input/' + os.path.basename(d))
                except OSError as err:
                    print(f'switcher: cannot open dongle mouse ({err}); wheel will leak', flush=True)

    def press(self):
        self.held = True
        if self.mouse:
            try:
                self.mouse.grab()
            except OSError:
                pass

    def wheel(self, value):
        if not (self.held and self.out.ui):
            return
        e = self.out.e
        if not self.active:
            self.out.ui.write(e.EV_KEY, e.KEY_LEFTALT, 1); self.out.ui.syn()
            self.active = True
        notches = max(1, round(abs(value) / 5))
        if value < 0:                           # wheel down -> next app
            self.out.key(e.KEY_TAB, notches)
        else:                                   # wheel up -> previous app
            self.out.ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
            self.out.key(e.KEY_TAB, notches)
            self.out.ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0); self.out.ui.syn()

    def release(self):
        self.held = False
        if self.active:
            self.out.ui.write(self.out.e.EV_KEY, self.out.e.KEY_LEFTALT, 0); self.out.ui.syn()
            self.active = False
        if self.mouse:
            try:
                self.mouse.ungrab()
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--button', type=int, default=2, help='control id that triggers dictation')
    ap.add_argument('--enter-button', type=int, default=1, help='control id whose click presses Enter')
    ap.add_argument('--switch-button', type=int, default=3,
                    help='control id that, held while scrolling, switches apps')
    ap.add_argument('--model', default='small.en', help='final transcription model')
    ap.add_argument('--preview-model', default='base.en', help='live preview model while held')
    ap.add_argument('--min-rms', type=float, default=150)
    ap.add_argument('--out', choices=['auto', 'type', 'clip'], default='auto')
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()

    from faster_whisper import WhisperModel
    print(f'loading {args.model} + {args.preview_model}...', flush=True)
    final = WhisperModel(args.model, device='cpu', compute_type='int8')
    preview = WhisperModel(args.preview_model, device='cpu', compute_type='int8')
    mic, out = Mic(), Output(args.out)
    switcher = Switcher(out)
    path = find_hidraw()
    print(f'ready: hold {args.button} to talk, click {args.enter_button} for Enter, '
          f'hold {args.switch_button} + scroll to switch apps '
          f'({path}, output={"type" if out.ui else "clipboard"})', flush=True)

    session = None
    with open(path, 'rb', buffering=0) as f:
        while True:
            r = f.read(64)
            if r[0] == 2 and len(r) >= 7 and r[6]:     # mouse report: wheel byte
                switcher.wheel(r[6] - 256 if r[6] > 127 else r[6])
                continue
            if r[0] != 4:
                continue
            ctrl, kind = r[2], r[3]
            if args.verbose:
                print(f'event ctrl={ctrl} {KIND.get(kind, kind)}', flush=True)
            if ctrl == args.enter_button and kind == 1 and out.ui:
                if session:
                    session.join()             # never send Enter before the text lands
                out.key(out.e.KEY_ENTER)
            elif ctrl == args.switch_button and kind == 3:
                switcher.press()
            elif ctrl == args.switch_button and kind == 4:
                switcher.release()
            elif ctrl == args.button and kind == 3:
                if session:
                    session.join()
                session = Session(mic, out, preview, final,
                                  time.monotonic() - PREROLL_S, args.min_rms)
                session.start()
            elif ctrl == args.button and kind == 4 and session:
                session.release()


if __name__ == '__main__':
    main()
