"""从 recorder.log 把「门槛丢掉的那些碎片」补回当天的数据文件。

为什么要有这个：门槛（min_duration_sec）决定一条记录写不写进 data/*.jsonl，
不够就直接丢。门槛设大过的时候，日志里明明有、表格上却是空白 —— 补全还会
把那段当成空档来问。日志里每一次「出现了」都有毫秒时间，可以原样补回去。

★ 2026-11-13 重写：原来只认**最后一次启动之后**那一段（`starts[-1]`），
  因为那时候只需要救 11-07 的 20 分钟。可 11-05 和 11-06 整天都在门槛
  500 秒下面 —— 日志里 `[丢]` 分别是 306 段（3.75 小时）和 580 段（6.04
  小时），一天得救好几个小时，全在日志中间。所以改成逐段认日期：

  ① 日志里凡是带日期的行，长这样
         [2026-11-06T12:06:17.940] 采集启动（事件驱动）
     它就是**这一段下面那些缩进行**的日期上下文。11-06 那天有 17 个这种
     头部，平均一个多小时一个，够密。
  ② 缩进行的钟点只有时分秒，日期从上下文拿。一个头部下面要是跨了午夜
     （钟点往回跳超过 2 小时），就把日偏移 +1。
  ③ 一次会话 = 「+ 程序 出现了 t0」 ＋ 收尾三种之一：
         [丢] 程序 只待了 N 秒        → 结束 = t0 + N（被门槛丢掉的）
         -   程序 切走了 t1（一共…）  → 结束 = t1（转正了的）
         ⏸  停了…（t1 起停记…）      → 结束 = t1（人走了，停记）
     兜底：还没收尾就又「出现了」下一条，就用下一条的开始封口。
  ④ exe 从现有记录里按 app 名字反查（同一个程序哪天都是同一个路径）。
  ⑤ 写回走 store.merge_day：按 sid 覆盖，已经在的不重复。

用法：
  python tools/logbackfill.py 2026-11-05 2026-11-06          # 预演，不写
  python tools/logbackfill.py 2026-11-05 2026-11-06 --write  # 真写
  python tools/logbackfill.py 2026-11-05 --list              # 连每一段都列出来
  python tools/logbackfill.py 2026-11-07 --from 22:22:58 --to 22:43:38 --write

  --min 600   只补活过这么多秒的（默认 30，和现在的记录门槛一致）
  --data 目录 拿副本预演用：读写都指到那个目录，真数据一字节不碰
"""
import os
import re
import sys
import json
from collections import defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store.store as ui_store            # noqa: E402
import ui.edits as ui_edits               # noqa: E402
from collector.recorder import make_sid   # noqa: E402

PAT_HEAD = re.compile(r"^\[(\d{4})-(\d{2})-(\d{2})T\d\d:\d\d:\d\d\.\d{3}\]")
PAT_APPEAR = re.compile(r"^\s+\+ (.+?)\s+出现了\s+(\d\d):(\d\d):(\d\d)\.(\d{3})")
PAT_DROP = re.compile(r"^\s+\[丢\]\s+(.+?)\s+只待了\s+(\d+)\s+秒")
# 「- 程序 X 12:26:22.016」里的 X 有三种说法，都要认 —— 只认「切走了」
# 会漏掉「关掉了」（把窗口关了）和「你走开了」（人离开，同一条记录收尾），
# 实测 4893 段里有 167 段落在了这个缝里，被当成"没有收尾"扔掉。
PAT_LEAVE = re.compile(
    r"^\s+-\s+(.+?)\s+(?:切走了|关掉了|你走开了)\s+(\d\d):(\d\d):(\d\d)\.(\d{3})")
PAT_PAUSE = re.compile(r"^\s+⏸ .*?（(\d\d):(\d\d):(\d\d)\.(\d{3}) 起停记")


def _clock(day, hh, mm, ss, ms, plus_days=0):
    return datetime(day.year, day.month, day.day, int(hh), int(mm), int(ss),
                    int(ms) * 1000) + timedelta(days=plus_days)


def parse_log(path):
    """→ [{'start':dt, 'end':dt, 'app':str}]，绝对时刻，跨天的按开始那天算。

    ★ 为什么不像原来那样拿钟点去现有记录里"对锚"：一段一段救的时候，锚是
      必要的（当时的日志切片里没日期）；现在每段都有日期头部，对锚反而多一层
      不确定性 —— 锚点错一格，整段就补到隔壁那天去了。
    """
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    day = None            # 当前日期上下文
    plus_days = 0         # 这个头部下面又跨了几次午夜
    last = None           # 上一条事件的绝对时刻（判跨天用）
    open_row = None       # 还没收尾的那条会话（同一时刻只会有一条）
    done = []
    unclosed = 0          # 到了区块末尾还没收尾的（次数，用来报告）

    def close(row, end):
        row = dict(row)
        row["end"] = end
        if row["end"] > row["start"]:
            done.append(row)

    def abandon(row):
        """收不了尾的那条，只能扔掉。

        ★ 2026-11-13 修：原来"还没收尾就又出现了下一条"就当它的结束 ——
          实测 11-05 的 13:33:39 单机游戏 撞上一次采集器停机（14:41 停、16:07
          重开，日志里 14:41–16:07 一行都没有），拿 16:07:51 那条的开始当
          结尾，等于凭空给它记了 1 小时 26 分。★ 宁可少补，不许编：
          日志里没有明确的收尾（[丢] / 切走了 / 起停记），这一段就不要。
        """
        nonlocal unclosed
        unclosed += 1

    for ln in lines:
        m = PAT_HEAD.match(ln)
        if m:
            # 新的日期头部：日期是准的，午夜偏移清零，跨天计时也重来。
            # ★ 上一段还没收尾 —— 说明中间采集器停了（关机/重启/被杀），
            #   那一段的结束时间日志里没有，直接扔掉，别猜。
            if open_row:
                abandon(open_row)
                open_row = None
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
            plus_days, last = 0, None
            continue
        if day is None:
            continue                       # 日志开头那些还没进任何头部

        m = PAT_APPEAR.match(ln)
        if m:
            t = _clock(day, *m.groups()[1:], plus_days)
            if last and t < last - timedelta(hours=2):
                plus_days += 1             # 钟点往回跳 = 过了午夜
                t += timedelta(days=1)
            last = t
            if open_row:                   # 上一条没等到收尾就又切走了
                abandon(open_row)
            open_row = {"start": t, "app": m.group(1).strip()}
            continue

        m = PAT_DROP.match(ln)
        if m:
            app, sec = m.group(1).strip(), int(m.group(2))
            if open_row and open_row["app"] == app:
                close(open_row, open_row["start"] + timedelta(seconds=sec))
                open_row = None
            continue

        m = PAT_LEAVE.match(ln)
        if m:
            t = _clock(day, *m.groups()[1:], plus_days)
            if last and t < last - timedelta(hours=2):
                t += timedelta(days=1)
            last = t
            if open_row and open_row["app"] == m.group(1).strip():
                close(open_row, t)
                open_row = None
            continue

        m = PAT_PAUSE.match(ln)
        if m:
            t = _clock(day, *m.groups(), plus_days)
            if last and t < last - timedelta(hours=2):
                t += timedelta(days=1)
            last = t
            if open_row:
                close(open_row, t)
                open_row = None
    if open_row:
        abandon(open_row)
    print(f"  （{unclosed} 段没有收尾 —— 撞上停机或日志截断，扔掉不补）")
    return done


def all_records(data_dir):
    for f in sorted(os.listdir(data_dir)):
        if f.endswith(".jsonl"):
            for s in ui_store.read_day(data_dir, f[:-6]):
                yield s


def busy_of(data_dir, day):
    """这一天**已经被占住**的时间段：已有记录 + 手记（+ 被改过时间的记录）。

    ★ 手记必须算进来（2026-11-13 预演时发现的）：11-07 下午 13:57–17:54 那段
      正好是门槛 500 秒丢掉的那四个小时，用户当时自己写了一句话「玩肉鸽游戏
      和单机游戏」补上。日志里那一段还在（`+ 玩单机游戏 出现了 13:57:48` →
      `- 切走了 17:52:39`），照补的话页面上就是**两行同一个时段**，合计多出
      4 小时。手记本身是要算进合计的（`add: 1`），所以它占住的时间不补。

      真要把它换成真记录：先在页面上删掉那条手记，再跑一遍这个工具。

    ★ 被改过时间的记录也按改后的算：`{"s","e"}` 是用户拖出来的新起止，拿
      jsonl 里的原始时间当"占用"会把错误的地方挡住、把正确的地方让开。
    """
    ed = ui_edits.load(data_dir, day)
    out = []
    for s in ui_store.read_day(data_dir, day):
        e = ed.get(s.get("sid")) or {}
        if e.get("del"):
            continue
        if e.get("s") and e.get("e") and not e.get("add"):
            try:
                a0, b0 = ui_edits.as_datetimes(day, e["s"], e["e"])
            except (ValueError, TypeError):
                continue
        elif s.get("start") and s.get("end"):
            try:
                a0 = datetime.fromisoformat(s["start"])
                b0 = datetime.fromisoformat(s["end"])
            except ValueError:
                continue
        else:
            continue                      # 进行中的、没有结束时间的，不算占住
        # ★ 跨午夜：21:05–00:42 那种，按钟点拼回同一天就成了"结束早于开始"，
        #   区间负 3 小时 —— busy 里有负数，free_pieces 就整片算错（实测
        #   11-07 的 busy 合计是 -7.74 小时，短段全被当空档）。
        if b0 <= a0:
            b0 += timedelta(days=1)
        out.append((a0, b0))
    for v in ed.values():
        if not (v.get("add") and v.get("s") and v.get("e")):
            continue
        # ★ 必须走 edits.as_datetimes，不能自己 fromisoformat：手记的结束常常写成
        #   「24:00」，`datetime.fromisoformat("2026-11-06T24:00")` 直接抛错，
        #   然后被 except 吞掉 —— 那条手记就**不在 busy 里**了，它盖住的
        #   四个小时被当成空档照补，页面上就是两行同一个时段、合计多算 4 小时
        #   （11-06 的 21:28–24:00「玩肉鸽游戏」当场撞上这个）。
        try:
            a, b = ui_edits.as_datetimes(day, v["s"], v["e"])
        except (ValueError, TypeError):
            continue
        if b <= a:                        # 手记跨午夜：00:20 那种比 22:00 小
            b += timedelta(days=1)
        out.append((a, b))
    out.sort()
    return out


def intervals_by_app(data_dir, day):
    """{程序名: [(起, 止)]}，只算**已经在表里**的记录（不含手记）。

    为什么单列这个：一段补回来的碎片如果很短（不到 2 分钟），它会不会在页面上
    变成一张孤零零的「1 分」卡，取决于它旁边有没有**同一个程序**的另一条 ——
    `merge_fragments` 只拼同名、且相隔不到 `merge_gap_sec`（5 分钟）。
    所以短碎片只在"有同名邻居"时才值得补：补进去会被拼成一条，看不出痕迹；
    没有邻居的，补进去就是用户最烦的那种卡。
    """
    out = defaultdict(list)
    for s in ui_store.read_day(data_dir, day):
        if not (s.get("app") and s.get("start") and s.get("end")):
            continue
        try:
            a0 = datetime.fromisoformat(s["start"])
            b0 = datetime.fromisoformat(s["end"])
        except (ValueError, TypeError):
            continue
        if b0 > a0:
            out[s["app"]].append((a0, b0))
    return out


def free_pieces(a, b, busy, min_sec):
    """把 [a, b) 扣掉 busy 里已被占用的区间，返回剩下的碎片。

    ★ 为什么必须扣（2026-11-13 预演时当场发现的）：日志里那一段和表里已有的
      那条其实是**同一次开启**，但两边的开始时刻差了毫秒 —— 数据里存的是
      `13:16:37.827`，日志里打的是 `13:16:37.826`，`make_sid` 是按
      `exe|start` 算的，差一位就是另一个 sid，去重完全拦不住。11-05 有 1 段、
      11-06 有 2 段、11-07 有 2 段是这种，加起来 1.7 小时 —— 直接写进去就是
      平白多算出 1.7 小时，用户最恨的"数字虚高"。

    ★ 判据用**时间**而不是 sid：前台同一时刻只有一个窗口，所以一段真实会话
      不可能和表里已有的记录在时间上叠着。叠着就是同一条，扣掉。
    """
    pieces = [(a, b)]
    for x, y in busy:
        nxt = []
        for s, e in pieces:
            if y <= s or x >= e:      # 不相交
                nxt.append((s, e))
                continue
            if x > s:
                nxt.append((s, min(x, e)))
            if y < e:
                nxt.append((max(y, s), e))
        pieces = nxt
    return [(s, e) for s, e in pieces if (e - s).total_seconds() >= min_sec]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    days = [a for a in args if re.fullmatch(r"\d{4}-\d{2}-\d{2}", a)]
    if not days:
        raise SystemExit(__doc__)
    write = "--write" in args
    show_all = "--list" in args
    lo = args[args.index("--from") + 1] if "--from" in args else None
    hi = args[args.index("--to") + 1] if "--to" in args else None
    min_sec = int(args[args.index("--min") + 1]) if "--min" in args else 30

    # --data 可以指到别处（拿副本预演用，真数据一字节不碰）
    data_dir = (args[args.index("--data") + 1] if "--data" in args
                else os.path.join(ROOT, "data"))
    log = parse_log(os.path.join(ROOT, "logs", "recorder.log"))
    print(f"日志里解析出 {len(log)} 段会话（含门槛丢掉的）")

    exe_of, title_of = {}, {}
    have = {}
    busy = {}
    for s in all_records(data_dir):
        a = s.get("app")
        if a and s.get("exe"):
            exe_of.setdefault(a, s["exe"])
            title_of.setdefault(a, s.get("title") or "")
    for d in days:
        rows = ui_store.read_day(data_dir, d)
        have[d] = {s.get("sid") for s in rows}
        busy[d] = busy_of(data_dir, d)
        by_app = intervals_by_app(data_dir, d)

    # 拼碎片的间隔（`merge_gap_sec`）要和页面上一致：页面上 5 分钟之内同名
    # 的碎片会拼成一条，这里判断"短碎片有没有邻居"得用同一个数。
    try:
        with open(os.path.join(ROOT, "config", "config.json"), encoding="utf-8") as f:
            gap_sec = float(json.load(f).get("merge_gap_sec", 300) or 300)
    except (OSError, ValueError):
        gap_sec = 300.0
    unknown = defaultdict(int)
    for d in days:
        stamp_lo = datetime.fromisoformat(f"{d}T{lo}") if lo else None
        stamp_hi = datetime.fromisoformat(f"{d}T{hi}") if hi else None
        picked, per_app = [], defaultdict(float)
        skip_have = skip_min = skip_tiny = 0
        skip_busy = 0.0
        for row in log:
            st, en = row["start"], row["end"]
            if st.date().isoformat() != d:
                continue
            if stamp_lo and st < stamp_lo:
                continue
            if stamp_hi and st > stamp_hi:
                continue
            sec = (en - st).total_seconds()
            if sec < min_sec:
                skip_min += 1
                continue
            app = row["app"]
            exe = exe_of.get(app)
            if not exe:
                unknown[app] += 1
                continue
            pieces = free_pieces(st, en, busy[d], min_sec)
            skip_busy += sec - sum((e0 - s0).total_seconds() for s0, e0 in pieces)
            for s0, e0 in pieces:
                # 抠掉和被占区间重叠的部分之后只剩一点边角 → 不要。
                # 例：手记写到 24:00，日志里那一段跑到 00:01，剩下 61 秒，
                # 单独成行又是一张「1 分」的卡。这是边界残留，不是新发现的时间。
                if (e0 - s0).total_seconds() < min_sec and (e0 - s0).total_seconds() < sec:
                    continue
                # 两分钟以内的碎片：只有挨着同程序的另一条才补 —— 补进去会被
                # `merge_fragments` 拼成一条，看不出痕迹；没有邻居就是一张
                # 孤零零的「1 分」卡（用户 2026-11-13 问过的那种）。
                if (e0 - s0).total_seconds() < 120 and not any(
                        a1 - timedelta(seconds=gap_sec) <= e0
                        and s0 <= b1 + timedelta(seconds=gap_sec)
                        for a1, b1 in by_app.get(app, [])):
                    skip_tiny += 1
                    continue
                sid = make_sid(exe, s0.isoformat(timespec="milliseconds"))
                if sid in have[d]:
                    skip_have += 1
                    continue
                picked.append({
                    "sid": sid, "exe": exe, "app": app,
                    "title": title_of.get(app, ""),
                    "titles": [title_of[app]] if title_of.get(app) else [],
                    "start": s0.isoformat(timespec="milliseconds"),
                    "end": e0.isoformat(timespec="milliseconds"),
                    "last": e0.isoformat(timespec="milliseconds"),
                    "src": "日志回填", "promoted": True,
                })
                per_app[app] += (e0 - s0).total_seconds()

        total = sum(per_app.values())
        print(f"\n{d}：能补 {len(picked)} 段，共 {total / 3600:.2f} 小时"
              f"（短于 {min_sec} 秒 {skip_min} 段、孤零零不到 2 分 {skip_tiny} 段、"
              f"和已有记录/手记叠着 {skip_busy / 3600:.2f} 小时，没补）")
        for app, sec in sorted(per_app.items(), key=lambda kv: -kv[1]):
            n = sum(1 for r in picked if r["app"] == app)
            print(f"  {app:<22} {n:>3} 段  {int(sec // 3600)} 小时 {int(sec % 3600 // 60)} 分")
        if show_all and picked:
            for r in sorted(picked, key=lambda r: r["start"]):
                print(f"    {r['start'][11:19]} – {r['end'][11:19]}  {r['app']}")
        if write and picked:
            ui_store.merge_day(data_dir, d, picked)
            print(f"  → 已写进 data/{d}.jsonl")

    if unknown:
        print("\n⚠ 这些名字在现有记录里找不到 exe（没补）：")
        for app, n in sorted(unknown.items(), key=lambda kv: -kv[1]):
            print(f"  {app}  {n} 段")
    if not write:
        print("\n（只是看一眼，没写。加 --write 才真写）")


if __name__ == "__main__":
    main()
