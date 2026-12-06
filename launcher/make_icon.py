"""生成 Horizon Agents 圖示（地平線 + 半個太陽），純標準庫寫 PNG / ICO。用法：python make_icon.py 輸出.ico"""
import math
import struct
import sys
import zlib


def capsule(px, py, ax, ay, bx, by, r):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy) - r


def rrect(px, py, x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx, qy = abs(px - cx) - hx, abs(py - cy) - hy
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


SUN = (0.5, 0.60)
RAYS = [(math.cos(a), math.sin(a)) for a in (math.radians(d) for d in (200, 240, 270, 300, 340))]


def shade(u, v):
    """返回 (r,g,b,a)，0..1。"""
    if rrect(u, v, 0.04, 0.04, 0.96, 0.96, 0.22) > 0:
        return (0, 0, 0, 0)
    t = v
    bg = (0.886 * (1 - t) + 0.776 * t, 0.553 * (1 - t) + 0.380 * t, 0.424 * (1 - t) + 0.247 * t)
    white = False
    sx, sy = SUN
    if v <= sy and math.hypot(u - sx, v - sy) <= 0.19:
        white = True
    for cx, cy in RAYS:
        if capsule(u, v, sx + cx * 0.26, sy + cy * 0.26, sx + cx * 0.33, sy + cy * 0.33, 0.025) <= 0:
            white = True
    if capsule(u, v, 0.2, 0.665, 0.8, 0.665, 0.03) <= 0:
        white = True
    if capsule(u, v, 0.34, 0.775, 0.66, 0.775, 0.026) <= 0:
        return (bg[0] * 0.3 + 0.7, bg[1] * 0.3 + 0.7, bg[2] * 0.3 + 0.7, 1)
    return (1, 1, 1, 1) if white else (*bg, 1)


def render(size, ss=4):
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for j in range(ss):
                for i in range(ss):
                    r, g, b, a = shade((x + (i + 0.5) / ss) / size, (y + (j + 0.5) / ss) / size)
                    acc[0] += r * a; acc[1] += g * a; acc[2] += b * a; acc[3] += a
            n = ss * ss
            a = acc[3] / n
            if a > 0:
                row += bytes([round(acc[0] / acc[3] * 255), round(acc[1] / acc[3] * 255), round(acc[2] / acc[3] * 255), round(a * 255)])
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


sizes = [16, 24, 32, 48, 64, 128, 256]
pngs = [render(s, 6 if s <= 48 else 3) for s in sizes]
out = struct.pack("<HHH", 0, 1, len(sizes))
offset = 6 + 16 * len(sizes)
for s, p in zip(sizes, pngs):
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), offset)
    offset += len(p)
out += b"".join(pngs)
open(sys.argv[1], "wb").write(out)
open(sys.argv[1].replace(".ico", ".png"), "wb").write(pngs[-1])
print("ok", len(out))
