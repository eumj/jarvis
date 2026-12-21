"""Draw the Jarvis pixel-star icon and write jarvis/web/static/favicon.ico.

A hand-drawn 16x16 sprite (gold star, orange lower half, black outline, on a dark
tile with a blue rim) scaled up nearest-neighbour, so it stays pixel-sharp at
16/32/48/256 px. Pure standard library: PNG via zlib, PNG-in-ICO.

    python scripts/make_icon.py
"""
import struct
import zlib
from pathlib import Path

SPRITE = """
BBBBBBBBBBBBBBBB
B......##......B
B.....#yy#.....B
B.....#wy#.....B
B....#ywyy#....B
B#####yyyy#####B
B#yyyyyyyyyyyy#B
B.#yyyyyyyyyy#.B
B..#yyyyyyyy#..B
B...#yyyyyy#...B
B...#oooooo#...B
B..#oooooooo#..B
B..#ooo##ooo#..B
B.#oo#....#oo#.B
B..##......##..B
BBBBBBBBBBBBBBBB
"""
COLORS = {".": (26, 28, 44), "B": (59, 93, 201), "y": (255, 205, 117), "o": (239, 125, 87),
          "#": (13, 14, 24), "w": (255, 255, 255)}
OUT = Path(__file__).resolve().parent.parent / "jarvis" / "web" / "static" / "favicon.ico"


def sprite():
    rows = SPRITE.strip().splitlines()
    assert len(rows) == 16 and all(len(r) == 16 for r in rows), "sprite must be 16x16"
    return [[COLORS[ch] for ch in r] for r in rows]


def png(img, scale):
    n = len(img)
    size = n * scale
    raw = b"".join(
        b"\x00" + b"".join(bytes(img[y // scale][x // scale]) + b"\xff" for x in range(size))
        for y in range(size))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(img, sizes=(16, 32, 48, 256)):
    images = [png(img, s // len(img)) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + entries + b"".join(images)


if __name__ == "__main__":
    OUT.write_bytes(ico(sprite()))
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
