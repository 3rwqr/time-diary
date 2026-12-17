"""把历史数据里「不该记的窗口」清掉。

★ 为什么需要它

  2026-10-29 发现数据里有这样的记录：

      12:31  12:32  Microsoft.Windows.Search_cw          （Windows 搜索框）
      12:47  12:47  Microsoft.Windows.StartMenuExperienceHost_cw  （开始菜单）
      13:22  13:26  Microsoft.Windows.StartMenuExperienceHost_cw  268 秒

  用户的反应是「我并没有打开过这些窗口」—— 确实没有，这些是系统在你按 Win 键时
  弹出的壳层零件。根因是事件路径没有读到配置里的排除名单（详见 collector/window_filter.py）。

  代码修好之后，这些记录不会再产生；但已经写进文件的还在，所以需要清一次。

★ 只删「硬道理」，不删「你当时的配置」

  判定用 why_skip(exe, title, {})：故意传空配置，只用内置规则
  （SystemApps / 系统壳层进程 / 包名标题 / 取不到进程）。

  为什么不用你的配置：exclude_exe 里现在写着 explorer.exe、Taskmgr.exe 这些，
  那是「你此刻不想记」的意思，不代表历史里那些记录是错的。
  要是把历史按当前配置重判，会连「翻文件」这种真实记录一起删掉。

  想按配置也清一遍，加 --respect-config。

  另外还会清掉「时长不足门槛却留在文件里」的残渣 —— 那是转正后翻案的漏网。

用法：
  python tools/clean_records.py                 只体检，打印清单，不动任何文件
  python tools/clean_records.py --apply         真的删（先备份到 logs/backup-data/）
  python tools/clean_records.py --respect-config 顺带按当前配置里的排除名单清
"""

import argparse
import glob
import json
import os
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from collector.window_filter import why_skip  # noqa: E402
import store.store as store  # noqa: E402


def span_sec(s: dict) -> float:
    """这条记录活了多久。没有 end（进行中）返回 -1，表示不参与判断。"""
    if not s.get("end"):
        return -1.0
    try:
        a = datetime.fromisoformat(s["start"])
        b = datetime.fromisoformat(s["end"])
    except Exception:
        return -1.0
    return max(0.0, (b - a).total_seconds())


def judge(s: dict, cfg: dict, min_dur: float):
    """返回 (该不该删, 原因)。min_dur 为 None 表示不按时长判。"""
    reason = why_skip(s.get("exe", ""), s.get("title", ""), cfg)
    if reason:
        return True, reason

    if min_dur:                       # 只有显式要求时才判时长，见下面注释
        sec = span_sec(s)
        if sec >= 0 and sec < min_dur:
            return True, f"只待了 {sec:.0f} 秒，不够 {int(min_dur)} 秒"
    return False, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真的删除（默认只打印）")
    ap.add_argument("--respect-config", action="store_true",
                    help="连你配置里排除的程序也一起清")
    ap.add_argument("--min", type=float, default=None,
                    help="顺便按这个时长门槛清（秒）。不填就只看系统壳层，不判时长")
    args = ap.parse_args()

    raw = json.load(open(os.path.join(ROOT, "config", "config.json"), encoding="utf-8"))
    cfg = raw if args.respect_config else {}
    # ★ 默认不判时长。理由：历史记录是「当时按当时门槛」写下的，
    #   拿今天改过的门槛去回溯判定，会把一堆当时合格的记录一起删掉。
    #   2026-10-29 实测踩过：门槛已改成 300 秒，按它判会把 21 条正常记录全判死。
    min_dur = args.min

    data_dir = os.path.join(ROOT, raw.get("data_dir", "data"))
    files = sorted(glob.glob(os.path.join(data_dir, "20*.jsonl")))
    if not files:
        print(f"没找到数据文件：{data_dir}")
        return 0

    print(f"数据目录：{data_dir}")
    print(f"判定口径：{'内置规则 + 你的配置' if args.respect_config else '只用内置规则（不动你的配置）'}")
    print(f"时长门槛：{'不判（只看是不是系统壳层）' if not min_dur else str(int(min_dur)) + ' 秒'}\n")

    total_del = 0
    plan = {}
    for path in files:
        day = os.path.basename(path)[:-6]
        rows = store.read_day(data_dir, day)
        bad = []
        for s in rows:
            drop, reason = judge(s, cfg, min_dur)
            if drop:
                bad.append((s, reason))
        if bad:
            plan[day] = bad
            total_del += len(bad)
            print(f"【{day}】共 {len(rows)} 条，要删 {len(bad)} 条")
            for s, reason in bad:
                name = s.get("app") or "?"
                st = s.get("start", "")[11:19]
                en = (s.get("end") or "")[11:19] or "进行中"
                print(f"    {st} → {en}  {name:<34} {reason}")
            print()

    if not total_del:
        print("干净，没有要删的。")
        return 0

    print(f"合计要删 {total_del} 条。")
    if not args.apply:
        print("\n这是体检结果，没有改动任何文件。")
        print("确认要删就加 --apply 重跑一次（会先备份到 logs/backup-data/）。")
        return 0

    # 备份：一次一份，带时间戳，删错了能还原
    backup_dir = os.path.join(ROOT, "logs", "backup-data")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for day in plan:
        src = os.path.join(data_dir, f"{day}.jsonl")
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(backup_dir, f"{day}.jsonl.{stamp}.bak"))
    print(f"\n已备份到 {backup_dir}")

    removed = 0
    for day, bad in plan.items():
        sids = [s.get("sid") for s, _ in bad if s.get("sid")]
        n = store.drop_sids(data_dir, day, sids)
        # 没有 sid 的老数据：按 (start + exe) 手工过滤
        if n < len(bad):
            rows = store.read_day(data_dir, day)
            keys = {(s.get("start"), s.get("exe")) for s, _ in bad}
            kept = [r for r in rows if (r.get("start"), r.get("exe")) not in keys]
            if len(kept) != len(rows):
                store.write_day(data_dir, day, kept)
                n += len(rows) - len(kept)
        removed += n
        print(f"  {day}: 删了 {n} 条")

    print(f"\n完成，共删 {removed} 条。刷新界面就能看到结果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
