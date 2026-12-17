"""生成 assets/icon.ico（不依赖 Pillow，纯标准库自己画）。

为什么要自己画：不想为了一个 16×16 的图标去装第三方库，也不想用 Windows
自带那个灰扑扑的默认图标 —— 托盘里要能一眼认出是我们的程序。

图标内容：深底圆角方块 + 绿色钟面 + 深色指针。配色取自 ui/static/theme.css：
  --bg-card  #1D1D1B
  --accent   #97C459

用法（改了颜色/样式后重跑一次即可，托盘不用改）：
  python tools/make_icon.py
"""

import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "icon.ico")

BG = (0x1D, 0x1D, 0x1B)      # 底色
ACCENT = (0x97, 0xC4, 0x59)  # 钟面绿
SS = 4                       # 每个像素超采样 4×4，边缘才不会锯齿


def _rounded_rect(x, y, w, h, r):
    """返回一个判断「点是否在圆角矩形内」的函数。"""
    def inside(px, py):
        # 先缩到矩形内部，再算到圆角的距离
        cx = min(max(px, r), w - r)
        cy = min(max(py, r), h - r)
        dx = px - cx
        dy = py - cy
        return dx * dx + dy * dy <= r * r
    return inside


def render(size):
    """画一张 size×size 的 RGBA 图，返回 [(r,g,b,a), ...] 逐行。"""
    pad = size * 0.06
    rect = _rounded_rect(pad, pad, size - 2 * pad, size - 2 * pad, size * 0.22)
    cx = cy = size / 2.0
    face_r = size * 0.315
    hand_w = max(size * 0.095, 1.05)

    rows = []
    step = 1.0 / SS
    for py in range(size):
        row = []
        for px in range(size):
            bg_hit = face_hit = hand_hit = 0
            for sy in range(SS):
                for sx in range(SS):
                    x = px + (sx + 0.5) * step
                    y = py + (sy + 0.5) * step
                    if not rect(x, y):
                        continue
                    bg_hit += 1
                    d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
                    if d > face_r:
                        continue
                    face_hit += 1
                    # 两根指针：中心→12 点，中心→3 点
                    up = abs(x - cx) <= hand_w / 2 and (cy - face_r * 0.74) <= y <= cy
                    right = abs(y - cy) <= hand_w / 2 and cx <= x <= (cx + face_r * 0.56)
                    if up or right:
                        hand_hit += 1

            n = SS * SS
            if bg_hit == 0:
                row.append((0, 0, 0, 0))
                continue
            a = int(round(255 * bg_hit / n))
            dark = bg_hit - face_hit + hand_hit   # 底色 + 指针
            green = face_hit - hand_hit           # 绿色钟面
            r = (ACCENT[0] * green + BG[0] * dark) / n
            g = (ACCENT[1] * green + BG[1] * dark) / n
            b = (ACCENT[2] * green + BG[2] * dark) / n
            row.append((int(round(r)), int(round(g)), int(round(b)), a))
        rows.append(row)
    return rows


def to_png(rows, size):
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    raw = bytearray()
    for row in rows:
        raw.append(0)  # 过滤类型：None
        for (r, g, b, a) in row:
            raw += bytes((r, g, b, a))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def to_ico(images):
    """images = [(size, png_bytes), ...]。Vista 以后 ICO 里可以直接放 PNG。"""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    blobs = b""
    offset = 6 + 16 * count
    for size, blob in images:
        wh = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", wh, wh, 0, 0, 1, 32, len(blob), offset + len(blobs))
        blobs += blob
    return header + entries + blobs


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        images.append((size, to_png(render(size), size)))
    with open(OUT, "wb") as f:
        f.write(to_ico(images))
    print(f"已生成 {OUT}  ({os.path.getsize(OUT)} 字节，{len(images)} 种尺寸)")


if __name__ == "__main__":
    main()
