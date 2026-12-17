"""清理 logs 目录里过期的截图和日志。

默认**只看不删**（干跑）：先列出会删哪些、能省多少空间，你确认后再加 `--apply`。

为什么需要它：
  这个目录从 2026-10-28 一路积累，本机已经 136MB，绝大部分是调试截图。
  截图里可能拍到桌面和日记内容 —— 留着既占地方，也让「把项目传到 GitHub」
  这件事多一层顾虑（虽然 .gitignore 已经排除了整个 logs/）。

用法：
    python tools/clean_logs.py              # 看会删什么（不删任何东西）
    python tools/clean_logs.py --days 7     # 只留最近 7 天
    python tools/clean_logs.py --apply      # 真的删

只动这三种后缀：.png .jpg .log
不碰 .restart / .restarted / .fill-opened / .cfg-loaded.json 这类状态标记 ——
它们体积很小，删了会让程序以为「今天还没提醒过」。
"""

import argparse
import json
import os
import time


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config", "config.json")
SUFFIXES = (".png", ".jpg", ".jpeg", ".log")
KEEP_NAMES = {".restart", ".restarted", ".fill-opened", ".cfg-loaded.json"}


def log_dir() -> str:
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            name = json.load(f).get("log_dir") or "logs"
    except (OSError, ValueError):
        name = "logs"
    return os.path.join(ROOT, name)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def collect(base: str, days: int) -> list:
    """[(路径, 大小, 修改时间)]，只收 base 目录内、够老、够安全的文件。"""
    base_real = os.path.realpath(base)
    cutoff = time.time() - days * 86400
    out = []
    for dirpath, _dirnames, filenames in os.walk(base):
        if not os.path.realpath(dirpath).startswith(base_real):
            continue                      # 万一有符号链接指到别处，不跟
        for name in filenames:
            if name in KEEP_NAMES or not name.lower().endswith(SUFFIXES):
                continue
            path = os.path.join(dirpath, name)
            real = os.path.realpath(path)
            if not real.startswith(base_real):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if st.st_mtime < cutoff:
                out.append((path, st.st_size, st.st_mtime))
    return sorted(out, key=lambda x: x[1], reverse=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="清理 logs 里过期的截图和日志")
    ap.add_argument("--days", type=int, default=30, help="保留最近多少天（默认 30）")
    ap.add_argument("--apply", action="store_true", help="真的删除；不加只列出清单")
    args = ap.parse_args()

    base = log_dir()
    if not os.path.isdir(base):
        print(f"没有这个目录：{base}")
        return 1

    rows = collect(base, args.days)
    if not rows:
        print(f"{base} 里没有超过 {args.days} 天的截图或日志，不用清。")
        return 0

    total = sum(s for _p, s, _t in rows)
    print(f"目录：{base}")
    print(f"超过 {args.days} 天没动过的文件：{len(rows)} 个，合计 {human(total)}\n")
    for path, size, mtime in rows[:20]:
        rel = os.path.relpath(path, base)
        when = time.strftime("%Y-%m-%d", time.localtime(mtime))
        print(f"  {when}  {human(size):>9}  {rel}")
    if len(rows) > 20:
        print(f"  …… 还有 {len(rows) - 20} 个没列出来")

    if not args.apply:
        print("\n这是**干跑**，一个文件都没删。")
        print("确认清单没问题后，加 --apply 再跑一次：")
        print("    python tools/clean_logs.py --apply")
        return 0

    removed = failed = 0
    for path, _size, _mtime in rows:
        try:
            os.remove(path)
            removed += 1
        except OSError as e:
            failed += 1
            print(f"  删不掉：{path}（{e}）")
    print(f"\n已删除 {removed} 个，释放约 {human(total)}" + (f"，{failed} 个失败" if failed else ""))
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
