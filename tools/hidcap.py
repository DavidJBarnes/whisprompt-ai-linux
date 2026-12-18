#!/usr/bin/env python3
"""Dump every report from the WhisPrompt dongle's HID interface, timestamped."""
import glob, os, sys, time

def find():
    for d in glob.glob('/sys/class/hidraw/hidraw*'):
        if '303A:00008001' in open(f'{d}/device/uevent').read():
            return '/dev/' + os.path.basename(d)
    sys.exit('WhisPrompt dongle not found')

NAMES = {1: 'KBD  ', 2: 'MOUSE', 3: 'V-RPL', 4: 'V-EVT'}
path = sys.argv[1] if len(sys.argv) > 1 else find()
print(f'reading {path} (Ctrl-C to stop)', flush=True)
t0 = time.monotonic()
with open(path, 'rb', buffering=0) as f:
    while True:
        r = f.read(64)
        print(f'{time.monotonic()-t0:8.3f}  {NAMES.get(r[0], "?    ")} {r.hex(" ")}', flush=True)
