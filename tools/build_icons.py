"""把官方 Lucide 的 SVG 文件转成一个 JS 模块，供界面用。

为什么要脚本而不手抄 path：
  1. 手抄一个 path 的 60 个数字，错一位图标就变形，而且看不出来
  2. 以后想加图标，改下面 WANTED 列表重跑一次就行
  3. 顺带把 LICENSE 一起放到 vendor 目录，合规

用法：
  python tools/build_icons.py <lucide解压后的icons目录>
"""

import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "ui", "static", "vendor", "lucide")

# 界面上真正用到的图标。加图标就往这里加名字，然后在 SVG 目录里能找到同名文件。
WANTED = [
    "calendar-days",
    "chevron-left",
    "chevron-right",
    "settings",
    "refresh-cw",
    "clock",
    "list",
    "chart-column",
    "sun",
    "moon",
    "database",
    "gauge",
    "layers",
    "x",            # 记录右上角的删除叉（没有官方 SVG 时由 icons.js 的 EXTRA 垫着）
]

ATTRS = ("d", "x", "y", "width", "height", "rx", "ry", "cx", "cy", "r",
         "x1", "y1", "x2", "y2", "points", "transform")


def parse_svg(text: str) -> dict:
    """取出 <svg> 里的图形子元素，保留标签名和几何属性，丢掉 class/style。"""
    # 只保留 svg 内部，去掉外层 <svg ...> 和注释
    inner = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    inner = re.search(r"<svg[^>]*>(.*)</svg>", inner, flags=re.S)
    if not inner:
        return {}
    body = inner.group(1)

    shapes = []
    for tag, attrs_raw in re.findall(r"<([a-z]+)\s([^/>]*)/?>", body):
        if tag not in ("path", "rect", "circle", "line", "polyline", "polygon"):
            continue
        attrs = {}
        for name, value in re.findall(r'([a-z-]+)="([^"]*)"', attrs_raw):
            if name in ATTRS:
                attrs[name] = value
        if attrs:
            shapes.append({"t": tag, "a": attrs})
    return {"shapes": shapes}


def main():
    if len(sys.argv) < 2:
        print("用法: python tools/build_icons.py <lucide 的 icons 目录>")
        return 1
    src = sys.argv[1]

    os.makedirs(OUT_DIR, exist_ok=True)
    data = {}
    missing = []

    for name in WANTED:
        path = os.path.join(src, name + ".svg")
        if not os.path.exists(path):
            missing.append(name)
            continue
        with open(path, encoding="utf-8") as f:
            parsed = parse_svg(f.read())
        if parsed.get("shapes"):
            data[name] = parsed["shapes"]

    # 顺带把许可放进去（ISC 要求保留声明）
    lic = os.path.join(os.path.dirname(src), "LICENSE")
    if os.path.exists(lic):
        shutil.copy(lic, os.path.join(OUT_DIR, "LICENSE.txt"))

    out = os.path.join(OUT_DIR, "icons.js")
    with open(out, "w", encoding="utf-8") as f:
        f.write("// 自动生成，别手改。重新生成： python tools/build_icons.py <icons目录>\n")
        f.write("// 图标来自 Lucide v0.545.0（ISC 许可，见同目录 LICENSE.txt）\n")
        f.write("window.LUCIDE = ")
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    print(f"已生成 {out}")
    print(f"  收录 {len(data)} 个图标：{'、'.join(data)}")
    if missing:
        print(f"  ⚠ 这些名字在源目录里没找到：{'、'.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
