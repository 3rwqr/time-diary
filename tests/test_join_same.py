"""合并正文：「前端拼的那一次」和「服务端拼的那一次」必须字字相同。

跑法：python tests/test_join_same.py（需要本机有 node）

为什么要有这支测试：
    拖动合并的时候，浏览器先在本地拼一次（joinTwo），把结果发给服务端；
    而列表重新渲染时，服务端又从 app / detail 拼一次（_join_two）。两条路
    走的是同一套规矩，但一个是 JS、一个是 Python —— 只要哪天只改了一边，
    用户就会看到「同样的操作，刷新前是一句、刷新后是另一句」。

    这件事 2026-11-04 刚踩过一次：去重规则从「整句比」换成「小句比」，
    两边都得改。所以这里不写死期望值，而是**拿 Python 的输出当期望**，
    让 node 把 app.js 里那三个函数原样抠出来跑一遍，逐个比对。

    抽的是源码里真实的那几个函数（不是复制一份），所以只要函数名还在、
    没有被拆成依赖 DOM 的写法，改坏了这里就会红。
"""

import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "ui"))

import server  # noqa: E402

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}")
        print(f"      得到 {got!r}")
        print(f"      应为 {want!r}")


APP_JS = os.path.join(ROOT, "ui", "static", "app.js")


def grab(src, name):
    """从 app.js 里抠出一个顶层 function（到行首那个 } 为止）。"""
    m = re.search(r"\nfunction %s\([\s\S]*?\n}\n" % re.escape(name), src)
    if not m:
        raise SystemExit(f"✗ app.js 里找不到 function {name}() —— 改名了？")
    return m.group(0)


print("\n【一】app.js 本身语法过关")
try:
    r = subprocess.run(["node", "--check", APP_JS], capture_output=True, text=True)
    check("node --check 通过", r.returncode == 0, True)
    if r.returncode:
        print(r.stderr[-800:])
except FileNotFoundError:
    raise SystemExit("✗ 本机没有 node，跳过（这一支必须有 node 才有意义）")

# 同一批用例：真实数据那 6 条 + 几条边角
SIX = [
    "边看视频边用WorkBuddy",
    "用WorkBuddy，顺带在Edge上看时间日记",
    "在视频网站看桌面端直播间，顺手开着WorkBuddy",
    "在视频网站看互联网架构就这？1个故事讲清楚，顺手开着WorkBuddy",
    "用WorkBuddy",
    "在Edge上看时间日记，顺手开着WorkBuddy",
]
CASES = [
    ("玩肉鸽游戏，顺带在视频网站看三国杀", "在视频网站看三国杀"),
    ("在视频网站看三国杀", "玩肉鸽游戏，顺带在视频网站看三国杀"),
    ("玩肉鸽游戏", "玩肉鸽游戏"),
    ("玩肉鸽游戏", "在视频网站看视频"),
    ("边看视频边用WorkBuddy", "用WorkBuddy"),
    ("用WorkBuddy", "边看视频边用WorkBuddy"),
    ("在视频网站看视频甲，顺手开着WorkBuddy", "在视频网站看视频乙，顺手开着WorkBuddy"),
    ("玩，看视频", "玩单机游戏"),
    ("看视频,顺手开着WorkBuddy", "看视频,顺手开着WorkBuddy"),
    ("", "只有后面"),
    ("只有前面", ""),
    ("A，，B", "A"),
    ("写代码；听歌", "听歌；写代码"),
]
# 链式那 6 条：一步一步接，用例写成「累计文本, 下一条」
acc = ""
for s in SIX:
    CASES.append((acc, s))
    acc = server._join_two(acc, s)

print("\n【二】Python 侧先把答案算出来")
want = [server._join_two(a, b) for a, b in CASES]
check("13+6 组用例都算出了结果（没有报错）", len(want), len(CASES))
check("真实那 6 条最后拼成一句自然的话", want[-1],
      "边看视频边用WorkBuddy，顺带在Edge上看时间日记；"
      "在视频网站看桌面端直播间，顺手开着WorkBuddy；"
      "在视频网站看互联网架构就这？1个故事讲清楚")

print("\n【三】把 app.js 里那三个函数抠出来，用 node 跑同一批用例")
src = open(APP_JS, encoding="utf-8").read()
js = grab(src, "segsOf") + grab(src, "absorbSeg") + grab(src, "joinTwo")
prog = js + "\nconst CASES = " + json.dumps(CASES, ensure_ascii=False) + ";\n" + (
    "const out = CASES.map(c => { try { return joinTwo(c[0], c[1]); }"
    " catch (e) { return 'ERR:' + e.message; } });\n"
    "process.stdout.write(JSON.stringify(out));\n"
)
fd, path = tempfile.mkstemp(suffix=".js", dir=os.path.dirname(os.path.abspath(__file__)))
os.close(fd)
try:
    with open(path, "w", encoding="utf-8") as f:
        f.write(prog)
    r = subprocess.run(["node", path], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        print(r.stderr[-1200:])
        raise SystemExit("✗ node 跑挂了")
    got = json.loads(r.stdout)
finally:
    os.unlink(path)

check("条数对上", len(got), len(want))
bad = [(i, a, b) for i, ((a, b), g, w) in enumerate(zip(CASES, got, want)) if g != w]
check("前端每一次的拼法和服务端逐字相同", len(bad), 0)
for i, a, b in bad[:6]:
    print(f"      第 {i} 组 {a!r} + {b!r}")
    print(f"        JS   {got[i]!r}")
    print(f"        PY   {want[i]!r}")

print(f"\n=== {PASS} 项通过，{FAIL} 项失败 ===")
sys.exit(1 if FAIL else 0)
