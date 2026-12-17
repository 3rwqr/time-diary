# -*- coding: utf-8 -*-
"""把「同一时刻被算了两遍」的记录裁开 —— 后来者优先。

★ 为什么会有这种数据（2026-11-15 查出来的）

  10 月那版采集器把**后台开着的窗口也算「在用」**：浏览器一开就没关，于是
  一天里同时挂着好几条记录。实测 10-29 那天：

      38 条记录加起来 38.55 小时，真实跨越只有 12.81 小时（多算 25.7 小时）

  代码里那条铁律（「同一时刻只允许一条记录在账上」）是后来才补的 ——
  11-01 起一天都没有重复，只有 10-28 / 10-29 / 10-31 三天的历史数据脏着
  （10-28 多算 3 分钟、10-31 多算 22 分钟，可以不管；10-29 是唯一重灾区）。

★ 裁法：后来者优先

  依据是「你同一时刻只能看一个前台窗口，切过去之后旧的就不算了」。例：

      Edge   16:50 ──────────────────────── 01:02
      视频网站              18:49 ─────────────────── 01:02
      单机游戏                    19:47 ────── 00:40

  从晚往早处理，后来的先占：

      单机游戏  保住 19:47–00:40
      视频网站    只剩 18:49–19:47 和 00:40–01:02（被中间那条打穿了洞）
      Edge   只剩 16:50–18:49

  一条被切掉中间后可能剩下好几截，每截单独成一条，sid 依次加 `-2`、`-3`。
  **第一截保留原 sid** —— 手记和改动挂在原 sid 上，不能让它们找不到家。

★ 同一条起止完全相同的几条（10-29 有三次「同一毫秒开、同一毫秒关」，
  听歌 / WorkBuddy / 豆包 各一条）：留时间最长的，一样长就留 sid 最小的。
  那段到底谁在前台，数据里已经没有痕迹了，只能取一条。

用法：
  python tools/dedup_overlap.py                   扫全部日期，只列不写
  python tools/dedup_overlap.py 2026-10-29        看这一天裁完什么样
  python tools/dedup_overlap.py 2026-10-29 --write   真写（先备份到 logs/）
"""

import argparse
import io
import json
import os
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FMT = "%Y-%m-%dT%H:%M:%S.%f"


def parse(stamp):
    """带毫秒的 ISO 时间 → datetime。解析不了就 None。"""
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", ""))
    except (TypeError, ValueError):
        return None


def fmt(when):
    """datetime → 原来那种毫秒格式（`.030` 三位）。"""
    return when.strftime(FMT)[:-3]


def read_day(path):
    out = []
    with io.open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            d["_lineno"] = lineno
            out.append(d)
    return out


def cut(a, b, used):
    """把 [a, b) 减去 used 里的所有区间，返回剩下的段（按时间升序）。"""
    rest = [(a, b)]
    for u0, u1 in used:
        nxt = []
        for s, e in rest:
            if u1 <= s or u0 >= e:      # 不相交（贴着边也算不相交）
                nxt.append((s, e))
            else:
                if s < u0:
                    nxt.append((s, u0))
                if u1 < e:
                    nxt.append((u1, e))
        rest = nxt
        if not rest:
            break
    return rest


def dedup(recs, min_sec=1.0):
    """返回 (新记录列表, 统计)。用的就是「后来者优先」。"""
    timed = []
    loose = []
    for r in recs:
        a, b = parse(r.get("start")), parse(r.get("end"))
        if not a or not b or b <= a:
            loose.append(r)
            continue
        timed.append((a, b, r))

    # 从晚往早：先开始的会被后开始的切。
    # ★ 同一时刻开始的几条（10-29 有三次「同一毫秒开、同一毫秒关」）：**长的先占**。
    #   试过反过来（短的先占，理由是"短的那条更像真点进去用了一会儿"），结果更糟：
    #   16:31 那三条里只有 25 分钟的「听歌」把仅剩的 19 分钟全占了，WorkBuddy 和
    #   豆包一起消失。★ 真相是这批数据里**根本没有「谁在前台」的痕迹** —— 旧采集器
    #   记的是「窗口还开着多久」，三个窗口同时开就同时记。所以这里只能取最自洽的
    #   那个解释：存活最久的那条 = 一直待着被用的那条。
    timed.sort(key=lambda x: (x[0], x[1], str(x[2].get("sid") or "")))

    used = []
    out = []
    shortened = 0
    dropped = []
    for a, b, r in reversed(timed):
        pieces = [(s, e) for s, e in cut(a, b, used)
                  if (e - s).total_seconds() >= min_sec]
        if not pieces:
            dropped.append(r)
            used.append((a, b))
            continue
        if len(pieces) > 1 or pieces[0] != (a, b):
            shortened += 1
        for i, (s, e) in enumerate(pieces):
            nr = dict(r)
            nr.pop("_lineno", None)
            nr["start"] = fmt(s)
            nr["end"] = fmt(e)
            # `last` 是「最后一次看见」——裁完不能比 end 还晚
            if parse(nr.get("last")) and parse(nr.get("last")) > e:
                nr["last"] = fmt(e)
            if i:
                base = str(r.get("sid") or r.get("start"))
                nr["sid"] = "%s-%d" % (base, i + 1)
            out.append((s, nr))
        used.extend(pieces)

    for r in loose:
        r = dict(r)
        r.pop("_lineno", None)
        out.append((datetime.max, r))

    out.sort(key=lambda x: x[0])
    return [r for _, r in out], {"shortened": shortened, "dropped": dropped,
                                 "before": len(recs), "after": len(out)}


def span_union(recs):
    """这批记录覆盖的真实时间（并集）—— 裁前裁后都该等于它。"""
    rs = []
    for r in recs:
        a, b = parse(r.get("start")), parse(r.get("end"))
        if a and b and b > a:
            rs.append((a, b))
    rs.sort()
    merged = []
    for a, b in rs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return sum((b - a).total_seconds() for a, b in merged)


def sum_span(recs):
    tot = 0.0
    for r in recs:
        a, b = parse(r.get("start")), parse(r.get("end"))
        if a and b and b > a:
            tot += (b - a).total_seconds()
    return tot


def dup_seconds(recs):
    return sum_span(recs) - span_union(recs)


def main():
    ap = argparse.ArgumentParser(description="裁掉同一时刻算了两次的记录")
    ap.add_argument("date", nargs="?", help="YYYY-MM-DD，给了就只处理这一天")
    ap.add_argument("--write", action="store_true", help="真的写回文件（先备份）")
    ap.add_argument("--all", action="store_true", help="扫全部日期，只列有重复的")
    args = ap.parse_args()

    cfg_path = os.path.join(ROOT, "config", "config.json")
    try:
        data_dir = json.load(io.open(cfg_path, encoding="utf-8")).get("data_dir") or "data"
    except (IOError, ValueError):
        data_dir = "data"
    if not os.path.isabs(data_dir):
        data_dir = os.path.join(ROOT, data_dir)
    logs_dir = os.path.join(ROOT, "logs")

    files = []
    if args.date:
        files = [os.path.join(data_dir, args.date + ".jsonl")]
    else:
        import glob
        files = sorted(glob.glob(os.path.join(data_dir, "2026-*.jsonl")))

    touched = 0
    for path in files:
        if not os.path.exists(path):
            print("没有这个文件：", path)
            continue
        day = os.path.basename(path)[:-6]
        recs = read_day(path)
        dup = dup_seconds(recs)
        if not args.date and not args.all and dup < 60:
            continue
        print("=" * 62)
        print("%s   %d 条   相加 %.2fh   真实 %.2fh   多算 %.0f 分钟" % (
            day, len(recs), sum_span(recs) / 3600, span_union(recs) / 3600, dup / 60))
        if dup < 1:
            print("   没有重复，跳过")
            continue

        new, st = dedup(recs)
        print("   裁完 %d 条（%d 条被截短、%d 条被整条吞掉）" % (
            st["after"], st["shortened"], len(st["dropped"])))
        for r in st["dropped"]:
            print("      × 吞掉 %s → %s  %s" % (
                str(r.get("start"))[11:19], str(r.get("end"))[11:19], r.get("app")))
        print("   相加 %.2fh   真实 %.2fh   多算 %.0f 分钟" % (
            sum_span(new) / 3600, span_union(new) / 3600, dup_seconds(new) / 60))

        if args.date:
            print("   ---- 裁完的每一条 ----")
            for r in new:
                print("     %s → %s  %-14s %s" % (
                    str(r.get("start"))[11:23], str(r.get("end"))[11:23],
                    r.get("app") or "?", r.get("sid")))

        if args.write:
            bak = os.path.join(logs_dir, "backup-%s.jsonl.bak" % day)
            if not os.path.exists(bak):
                shutil.copy2(path, bak)
                print("   已备份 →", bak)
            with io.open(path, "w", encoding="utf-8", newline="\n") as f:
                for r in new:
                    r = dict(r)
                    r.pop("_lineno", None)
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            print("   已写回", path)
            touched += 1

    if args.write and touched:
        print("\n共改写 %d 个文件。页面上按 F5 就能看到新结果。" % touched)
    elif not args.write:
        print("\n（只是预演。要真写，加 --write）")


if __name__ == "__main__":
    main()
