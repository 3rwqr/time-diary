# -*- coding: utf-8 -*-
"""刻度条（`segs`）的自测：每一行「真实落在哪几段」。

     python tests/test_ruler.py

为什么要这个测试（2026-11-15）：

  用户连着两轮追问「我设的不是 15 分钟吗，昨天的怎么没到 15 分钟也写上去了」，
  并把三格设置并成了一条「最短写成一行」。并完他又问：

       「我总感觉现在逻辑上还有 bug，如果说时间可以叠着，你有没有更好的想法」

  查下来没有任何两条**真段落**重叠过 —— 错的是「16:35 – 18:18」这个写法：
  它让人以为这条行一直占着那 103 分钟，旁边再来一条 16:03 – 16:40 的，
  表上就成了"两件事同时进行"。实际 16:38:36 结束、16:39:29 才开始。

  所以表格多了一条刻度条，数据侧多了一个 `segs`。它必须守住四件事：

    1. 只有一段的行，那一段就是它的起止（不能凭空多出别的段）
    2. 多段拼成的行，几段加起来等于这一行的「多久」（不能拿跨度充数）
    3. 段和段不重叠、按时间递增（否则刻度条会画出重叠块，等于没修）
    4. 跨午夜的那一段也落在 0–1440 里、数字是往上走的（不是倒回 00:30 变很小）
"""

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.server as S      # noqa: E402

OK = 0


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


def write_day(tmp, date, rows):
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, f"{date}.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.makedirs(os.path.join(tmp, "edits"), exist_ok=True)
    with open(os.path.join(tmp, "edits", f"{date}.json"),
              "w", encoding="utf-8") as f:
        json.dump({}, f)


def rec(sid, app, start, end):
    return {"sid": sid, "exe": f"D:\\{app}.exe", "app": app, "title": app,
            "titles": [app], "start": start, "end": end}


# 门槛写死 15 分钟：不跟用户配置走，测试要能自己解释自己
CFG = dict(S.load_config(), min_row_sec=900, min_duration_sec=30,
           always_on_apps=[], exclude_exe=[], exclude_title_keywords=[])


def hm(minute):
    """0 = day_start（08:00）→ 钟点字符串，跨过 1440 就绕回来。"""
    t = (int(minute) + 480) % 1440
    return f"{t // 60:02d}:{t % 60:02d}"


def main():
    tmp = tempfile.mkdtemp(prefix="ruler-")
    try:
        write_day(tmp, "2026-11-20", [
            # 一条干净的单段
            rec("a1", "软件A", "2026-11-20T09:00:00", "2026-11-20T09:40:00"),
            # B 只有 5 分钟，够不到门槛 → 不算墙，软件C 的两段要合起来
            rec("b1", "软件B", "2026-11-20T10:00:00", "2026-11-20T10:05:00"),
            rec("c1", "软件C", "2026-11-20T09:40:00", "2026-11-20T10:00:00"),
            rec("c2", "软件C", "2026-11-20T10:05:00", "2026-11-20T10:50:00"),
            # 跨午夜：22:00–23:00，歇 10 分钟（没超过门槛），23:10 玩到次日 00:30
            rec("d1", "软件D", "2026-11-20T22:00:00", "2026-11-20T23:00:00"),
            rec("d2", "软件D", "2026-11-20T23:10:00", "2026-11-21T00:30:00"),
        ])
        d = S.build_day(CFG, tmp, "2026-11-20")
        rows = {}
        for r in d["rows"]:
            rows.setdefault(r["app"], []).append(r)

        print("【一】只有一段的行：那一段就是它的起止")
        a = rows["软件A"][0]
        ck("软件A 只有 1 段", len(a["segs"]) == 1, a["segs"])
        ck("这一段从 09:00 到 09:40", a["segs"][0] == [60, 100], a["segs"])
        ck("80 分钟 = 起止之差", (a["segs"][0][1] - a["segs"][0][0]) == a["sec"] // 60)

        print("\n【二】两段拼成的行：几段加起来等于「多久」")
        c = rows["软件C"][0]
        ck("软件C 有 2 段", len(c["segs"]) == 2, c["segs"])
        total = sum(b - x for x, b in c["segs"])
        ck("两段相加 = 65 分钟（20+45）", total == 65, total)
        ck("两段相加 = 行上写的时长", total == c["sec"] // 60, (total, c["sec"]))
        ck("跨度比时长长（中间那 5 分钟不属于它）",
           c["segs"][-1][1] - c["segs"][0][0] == 70, c["segs"])

        print("\n【三】段与段不重叠、按时间递增")
        for name, arr in rows.items():
            for r in arr:
                segs = r["segs"]
                ck(f"{name} 每段都是正的", all(b > x for x, b in segs), segs)
                ck(f"{name} 段不重叠", all(segs[i][1] <= segs[i + 1][0]
                                         for i in range(len(segs) - 1)), segs)

        print("\n【四】跨午夜：最后一段落在 0–1440 里，而且是往上走的")
        dd = rows["软件D"][0]
        ck("软件D 有 2 段", len(dd["segs"]) == 2, dd["segs"])
        ck("22:00 = 840 分钟（一天从 08:00 算起）", dd["segs"][0][0] == 840, dd["segs"])
        ck("次日 00:30 = 990，比 23:10 的 910 大（没倒回去）",
           dd["segs"][1] == [910, 990], dd["segs"])
        ck("所有段都在 0–1440 之间",
           all(0 <= x and b <= 1440
               for arr in rows.values() for r in arr for x, b in r["segs"]))

        print("\n【五】刻度条不参与算账")
        sum_sec = sum(r["sec"] for r in d["rows"])
        ck("合计就是各行之和（画刻度没改任何口径）",
           abs(d["total"] - sum_sec) <= 0, (d["total"], sum_sec))

        print(f"\n=== {OK} 项通过，0 项失败 ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
