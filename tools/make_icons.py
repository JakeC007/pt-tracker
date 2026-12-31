"""Generate the home-screen icons (five resistance bands on dark ink). Pure stdlib."""
import struct, sys, zlib

BG = (0x12, 0x20, 0x2B)
BANDS = [(0xF1, 0xC2, 0x32), (0xD6, 0x40, 0x2E), (0x2F, 0x8F, 0x52), (0x2B, 0x58, 0xA6), (0xEC, 0xEF, 0xF0)]


def png(path, size):
    s = size / 512
    w, gap, base = 56 * s, 24 * s, 400 * s
    x0 = (size - (5 * w + 4 * gap)) / 2
    bars = [(x0 + i * (w + gap), base - (140 + 40 * i) * s) for i in range(5)]
    raw = bytearray()
    r = w / 2
    for y in range(size):
        raw.append(0)
        for x in range(size):
            px = BG
            for i, (bx, top) in enumerate(bars):
                if bx <= x < bx + w and top <= y <= base:
                    cx = bx + r
                    inside = True
                    if y < top + r:  # rounded top cap
                        inside = (x + .5 - cx) ** 2 + (y + .5 - (top + r)) ** 2 <= r * r
                    elif y > base - r:  # rounded bottom cap
                        inside = (x + .5 - cx) ** 2 + (y + .5 - (base - r)) ** 2 <= r * r
                    if inside:
                        px = BANDS[i]
            raw += bytes(px)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw), 9)))
        f.write(chunk(b"IEND", b""))


out = sys.argv[1]
for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
    png(f"{out}/{name}", size)
print("icons written")
