"""一次跑完所有自测脚本。

用法：
    python tests/run_all.py              # 跑全部「不用人看着」的
    python tests/run_all.py --all        # 连需要真实窗口的也跑（会弹窗，别在没人时用）
    python tests/run_all.py --skip fillguard settings    # 跳过指定几支
    python tests/run_all.py --only fill                  # 只跑名字里含 fill 的

为什么要有这个文件：
    17 个脚本原来是一个个 `python tests/test_xxx.py` 手敲的，跑一轮要输 17 次。
    更麻烦的是没法「一条命令验证我没改坏东西」—— 而这正是公开仓库最需要的能力：
    别人 clone 下来，一条命令就知道是不是好的；以后自己改完也一样。

关于退出码：
    这些脚本没有一个统一的测试框架。约定是「失败就抛 SystemExit / AssertionError」，
    所以**子进程的退出码是可信的**：0 = 全过，非 0 = 有断言挂了。
    唯一要看一眼的是超时 —— 某个脚本卡住时按失败算，不能算通过。
"""

import os
import subprocess
import sys
import time

# Windows 的控制台默认不是 UTF-8 —— Git Bash 是，cmd 和 GitHub 的 CI 运行器不是。
# 底下每一支都会 print 中文进度，编码不对直接 UnicodeEncodeError 把整轮打断。
# 2026-12-12 第一次推到 GitHub 就是红在这个字上：'charmap' codec can't encode '\u8dd1'。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))

# 需要真实桌面窗口 / 真人看着点的，默认不跑：它们会弹窗、抢焦点，无人值守时没有意义。
NEEDS_DESKTOP = {"test_hook2", "test_minimize", "test_win"}

# 不需要桌面，但要调 Win32（找窗口、裁剪、前台）。本机能跑，Linux/Mac 和 CI 上跑不了。
NEEDS_WIN32 = {"test_fillguard", "test_fit"}

# 单支的上限。最长的是 fillguard（要等窗口自己消失），实测 2 分钟内。
TIMEOUT_SEC = 300


def discover(skip: set, only: str) -> list:
    names = sorted(n[:-3] for n in os.listdir(HERE)
                   if n.startswith("test_") and n.endswith(".py"))
    out = []
    for n in names:
        if n in skip:
            continue
        if only and only not in n:
            continue
        out.append(n)
    return out


def run_one(name: str) -> tuple:
    """跑一支，返回 (是否通过, 秒数, 最后几行输出)。"""
    path = os.path.join(HERE, name + ".py")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")   # 子进程统一吐 UTF-8，免得 936 解不开
    started = time.time()
    try:
        rep = subprocess.run([sys.executable, path], cwd=os.path.dirname(HERE),
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=TIMEOUT_SEC)
        code = rep.returncode
        text = rep.stdout.decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        code = -1
        text = (e.output or b"").decode("utf-8", errors="replace") + \
               f"\n[超时] 超过 {TIMEOUT_SEC} 秒还没结束"
    return code == 0, time.time() - started, text


def tail_lines(text: str, n: int = 3) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return " ｜ ".join(lines[-n:])[:160]


def main(argv: list) -> int:
    skip = set(NEEDS_DESKTOP)
    only = ""

    args = argv[1:]
    if "--all" in args:
        skip.clear()
        args = [a for a in args if a != "--all"]
    if "--skip" in args:
        i = args.index("--skip")
        for a in args[i + 1:]:
            if a.startswith("--"):
                break
            skip.add(a if a.startswith("test_") else "test_" + a)
    if "--only" in args:
        i = args.index("--only")
        only = args[i + 1] if i + 1 < len(args) else ""

    # 平台不对就别硬跑：Windows 特有的测试在别的系统上只会给出误导性的红叉。
    if sys.platform != "win32":
        skip |= NEEDS_WIN32

    tests = discover(skip, only)
    if not tests:
        print("没有可跑的测试（检查 --only / --skip）")
        return 1

    print(f"跑 {len(tests)} 支" + (f"，跳过 {len(skip)} 支" if skip else ""))
    print("=" * 70)

    failed = []
    total_sec = 0.0
    for i, name in enumerate(tests, 1):
        ok, sec, text = run_one(name)
        total_sec += sec
        mark = "通过" if ok else "失败"
        print(f"[{i:2d}/{len(tests)}] {name:<26} {mark}  {sec:5.1f}s  {tail_lines(text)}")
        if not ok:
            failed.append((name, text))

    print("=" * 70)
    print(f"合计 {len(tests)} 支，{len(tests) - len(failed)} 支通过，"
          f"{len(failed)} 支失败，用时 {total_sec:.1f}s")

    if failed:
        print("\n失败详情：")
        for name, text in failed:
            body = text.strip().splitlines()
            print(f"\n--- {name}（最后 15 行）---")
            print("\n".join(body[-15:]))
        return 1

    if skip:
        print(f"跳过：{', '.join(sorted(skip))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
