# -*- coding: utf-8 -*-
"""跨零点记录的自测：晚上玩到 00:38，这一天得是一整条。

    python tests/test_crossday.py

为什么要这个测试（2026-11-05，用户原话）：
    「昨天晚上11:30的时候并没有右下角提醒，今天起床打开电脑后也没有提醒」
    查提醒的过程中发现更严重的事：他 11-04 21:54 玩到次日 00:38，
    表格上**整段不见了**，还被并成「19:46–19:47，1 分钟」。

第一版修法（11-05）是**按 00:00 把记录劈成两半**：11-04 显示 21:54–23:59，
11-05 再补一段 00:00–00:38。账对上了，可看表的人眼里那一晚被劈成了两天。

用户 2026-11-07 说的就是这件事：
    「我玩一个游戏从晚上22点玩到第二天1点，这个日记不会记录22点到24在玩啥，
      而是没有记录……因为把00:00当成第二天了」

所以现在一天从 `day_start`（默认 08:00）算起（见 ui/dayclock.py）：
22:00 → 次日 01:00 是**一条**，落在同一天里，只在结束时间上标一句"次日"。

测八件事：
  一 当天：跨天那条是一整条，结束 00:38，标着 next
  二 次日：不再凭空补出 00:00 那一截（它已经在 11-04 里了）
  三 时长 = 原来那一条（2h44m），不用两天相加；11-05 的合计是 0
  四 用户那个真事：19:46 拖到 21:54 上合并，结束时间不能回退成 19:47
  五 空档里不再冒出「21:45–24:00」这种假空档
  六 凌晨 00:36 开始的记录归**前一天**
  七 进行中的记录（end 为空）不裁
  八 凌晨那段排在表格最后（不是按钟点字符串排的）
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.fill as F        # noqa: E402
import ui.server as S      # noqa: E402

OK = 0


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


def write_day(tmp, date, rows, edits=None):
    """写某一天的数据。edits 传 None = **把改动清空**（写一个空 JSON）。

    ★ 必须清空（2026-11-07 修测试）：上一节写下的 {"a1": {"join": "a2"}}
      不清掉的话会漏到下一节 —— 第六节明明只关心"凌晨那段归哪天"，
      却因为残留的合并设置把行并掉了，报出来的错跟真 bug 一模一样。
    """
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, f"{date}.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.makedirs(os.path.join(tmp, "edits"), exist_ok=True)
    with open(os.path.join(tmp, "edits", f"{date}.json"),
              "w", encoding="utf-8") as f:
        json.dump(edits or {}, f, ensure_ascii=False)


def rec(sid, app, start, end):
    return {"sid": sid, "exe": f"D:\\{app}.exe", "app": app, "title": app,
            "titles": [app], "start": start, "end": end}


CFG = S.load_config()


def build(tmp, date):
    return S.build_day(CFG, tmp, date)


def main():
    tmp = tempfile.mkdtemp(prefix="crossday-")
    try:
        # 用户真实那一晚：19:46 一小段，21:54 一直玩到次日 00:38
        write_day(tmp, "2026-11-04", [
            rec("a1", "玩单机游戏", "2026-11-04T19:46:04", "2026-11-04T19:47:21"),
            rec("a2", "玩单机游戏", "2026-11-04T21:54:52", "2026-11-05T00:38:55"),
        ])
        write_day(tmp, "2026-11-05", [])

        print("【一】当天：跨天那条是一整条（不再劈成两天）")
        d4 = build(tmp, "2026-11-04")
        one = [r for r in d4["rows"] if r["start"] == "21:54"]
        ck("21:54 那行还在", bool(one), str([r["start"] for r in d4["rows"]]))
        r = one[0]
        ck("结束是 00:38（不是 23:59）", r["end"] == "00:38", r["end"])
        ck("标着「跨过午夜」", r["next"] is True, str(r.get("next")))
        # 21:54:52 → 00:38:55 = 2h44m03s
        ck("时长 2 小时 44 分（9843 秒上下）", 9800 <= r["sec"] <= 9900, str(r["sec"]))

        print("【二】次日：不再凭空补出 00:00 那一截")
        d5 = build(tmp, "2026-11-05")
        ck("11-05 里没有 00:00 那行",
           not any(x["start"] == "00:00" for x in d5["rows"]),
           str([x["start"] for x in d5["rows"]]))

        print("【三】整条都在一天里，不用两天相加")
        ck("11-04 的合计里包含这 2h44m", d4["total"] >= 9800, str(d4["total"]))
        ck("11-05 合计是 0（那一晚没有别的记录）", d5["total"] == 0, str(d5["total"]))

        print("【四】拖到一起合并，结束时间不能回退成 19:47")
        # 用户 11-04 真做过这一次合并（data/edits/2026-11-04.json）
        write_day(tmp, "2026-11-04", [
            rec("a1", "玩单机游戏", "2026-11-04T19:46:04", "2026-11-04T19:47:21"),
            rec("a2", "玩单机游戏", "2026-11-04T21:54:52", "2026-11-05T00:38:55"),
        ], edits={"a1": {"join": "a2"}})
        d4 = build(tmp, "2026-11-04")
        ck("并成一行", len(d4["rows"]) == 1, str(len(d4["rows"])))
        one = d4["rows"][0]
        ck("开始是 19:46", one["start"] == "19:46", one["start"])
        ck("结束是 00:38（错的时候是 19:47）", one["end"] == "00:38", one["end"])
        ck("时长 4 小时上下", one["sec"] >= 15000, str(one["sec"]))

        print("【五】空档里不再冒出 21:45–24:00")
        write_day(tmp, "2026-11-04", [
            rec("a1", "玩单机游戏", "2026-11-04T19:46:04", "2026-11-04T19:47:21"),
            rec("a2", "玩单机游戏", "2026-11-04T21:54:52", "2026-11-05T00:38:55"),
        ])
        st = F.status(CFG, tmp, build(tmp, "2026-11-04"), "2026-11-04")
        gs = [(g["start"], g["end"]) for g in st["gaps"]]
        ck("没有 21:45 起的那段", not any(g[0] == "21:45" for g in gs), str(gs))
        ck("21:47–21:54 太短，也不端上来", not any(g[0] == "21:47" for g in gs), str(gs))
        ck("24:00 之后不算空档（那是睡觉时间，统计时间到午夜为止）",
           not any(g[0] in ("00:00", "24:00") for g in gs), str(gs))

        print("【六】凌晨 00:36 开始的记录归前一天")
        # ★ 11-04 这一天清空（2026-11-07）：原来留着上面那条 21:54→00:38，
        #   它会和 00:36 那段**重叠**，正常聚合就该并成"边玩单机游戏边玩肉鸽游戏"，
        #   压根不会出现单独的 00:36 行 —— 那是数据本身重叠，不是跨天出错。
        write_day(tmp, "2026-11-04", [])
        write_day(tmp, "2026-11-05", [
            rec("c9", "玩肉鸽游戏", "2026-11-05T00:36:48", "2026-11-05T00:45:32")])
        d4 = build(tmp, "2026-11-04")
        ck("11-04 这一页能看到凌晨那段",
           any(r["start"] == "00:36" for r in d4["rows"]),
           str([r["start"] for r in d4["rows"]]))
        d5 = build(tmp, "2026-11-05")
        ck("11-05 自己那一页看不到它", not d5["rows"], str(d5["rows"]))

        print("【七】进行中的记录（end 为空）不裁")
        write_day(tmp, "2026-11-06", [
            rec("d1", "用WorkBuddy", "2026-11-06T21:00:00", None)])
        d6 = build(tmp, "2026-11-06")
        ck("还在进行中", d6["rows"] and d6["rows"][0]["end"] is None,
           str(d6["rows"][:1]))

        print("【八】凌晨那段排在表格最后（不按钟点字符串排）")
        # ★ 2026-11-08 实测出来的：一天从 08:00 算起之后，凌晨 01:03 那条属于
        #   **这一天**。原来按 "HH:MM" 字符串排，"01:03" < "08:00" ——
        #   11-07 那一页顶上多出一条「01:03 现在 games」，看着像一天从凌晨开始。
        write_day(tmp, "2026-11-07", [
            rec("e1", "玩单机游戏", "2026-11-07T21:05:04", "2026-11-08T00:42:55"),
            # ★ 2026-11-15：这段原来只有 3 分钟（01:02:53–01:06:00）。现在
            #   「最短写成一行」默认 15 分钟，3 分钟的尾巴会被整条丢掉，
            #   这个测试就测不到"排序"了。拉长到 17 分钟，测的还是排序。
            rec("e2", "games", "2026-11-08T01:02:53", "2026-11-08T01:20:00"),
        ])
        write_day(tmp, "2026-11-08", [])
        d7 = build(tmp, "2026-11-07")
        order = [r["start"] for r in d7["rows"]]
        ck("21:05 在前、01:02 在后", order == ["21:05", "01:02"], str(order))

        print(f"\n=== {OK} 项通过，0 项失败 ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
