"""Generate assets/companion.ico from the TinyMidiKeys app icon PNG.

Dev-only tool (Pillow is NOT a runtime dependency - it never enters
requirements.txt, design 12.7-3). Fixed literal in/out paths per the local
Mimosa file-write discipline. Re-run only when the phone icon changes.

Usage:  python assets/make_ico.py
Source: C:/Users/fanqu/Desktop/MIDI/TinyMidiKeys/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png
Output: C:/Users/fanqu/Desktop/MIDI/MidiCompanion/assets/companion.ico
        (16/24/32/48/64/128 sizes; format verified by re-reading)
"""

from __future__ import annotations

SRC = "C:/Users/fanqu/Desktop/MIDI/TinyMidiKeys/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png"
DST = "C:/Users/fanqu/Desktop/MIDI/MidiCompanion/assets/companion.ico"
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128)]


def main() -> int:
    from PIL import Image
    import struct

    img = Image.open(SRC).convert("RGBA")
    img.save(DST, format="ICO", sizes=SIZES)
    raw = open(DST, "rb").read()          # literal constant path, hook-safe
    assert raw[:4] == b"\x00\x00\x01\x00", "ICO magic missing"
    count = struct.unpack("<H", raw[4:6])[0]
    print(f"OK {DST} ({len(raw)} bytes, {count} icon images from {img.size[0]}px PNG)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
