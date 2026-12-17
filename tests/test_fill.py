# -*- coding: utf-8 -*-
"""「补全日记」的自测：空档算得对不对、该不该提醒、跳过记得住。

    python tests/test_fill.py

测什么：
  一 统计时间（含 00:00 = 午夜）
  二 空档：挖洞 / 合并 / 太短的不算 / 今天只算到"现在"
  三 该不该提醒：开关、钟点、叉过没有、只提醒今天
  四 跳过 / 补过几段：记在磁盘上，重开还在
  五 设置项校验 + config.json 里真有这五项
  六 拿真实一天跑一遍：空档和表格上的行**一条都不重叠**
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.config_schema as schema   # noqa: E402
import ui.fill as F                 # noqa: E402
import ui.server as server          # noqa: E402

OK = 0


def ck(name, cond):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}")
        raise SystemExit(f"挂了：{name}")


def row(a, b):
    """一条记录只要起止 —— 空档只认这两样（sec 不参与，见 fill.gaps 的说明）。"""
    return {"start": a, "end": b}


TMP = tempfile.mkdtemp(prefix="fill-test-")

try:
    cfg = {
        "fill_enabled": True,
        "fill_time": "23:30",
        "day_start": "08:00",
        "day_end": "00:00",
        "fill_min_gap": 10,
    }

    print("【一】统计时间")
    a, b, sa, sb = F.window(cfg)
    ck("08:00 – 00:00 读作 480 – 1440（00:00 是午夜，不是零分钟）",
       (a, b) == (480, 1440))
    ck("结束显示成 24:00（「到 24:00」比「到 00:00」不容易读错）", sb == "24:00")
    a2, b2, _, _ = F.window({"day_start": "09:30", "day_end": "23:00"})
    ck("09:30 – 23:00 → 570 – 1380", (a2, b2) == (570, 1380))
    a3, b3, _, _ = F.window({"day_start": "08:00", "day_end": "06:00"})
    ck("结束早于开始（填歪了）→ 退回「到午夜」，不抛异常", (a3, b3) == (480, 1440))
    a4, b4, _, _ = F.window({"day_start": "乱写", "day_end": ""})
    ck("两个都填歪 → 用默认 08:00 – 24:00", (a4, b4) == (480, 1440))
    ck("提醒钟点 23:30 → 1410", F.remind_min(cfg) == 1410)
    ck("最短空档 10 分钟 → 600 秒", F.min_gap_sec(cfg) == 600)

    print("\n【二】空档")
    rows = [row("09:00", "10:00"), row("12:00", "13:00")]
    gs = F.gaps(rows, 480, 1440, 600)
    ck("两段记录挖出三段空档（08–09 / 10–12 / 13–24）",
       [(g["start"], g["end"]) for g in gs]
       == [("08:00", "09:00"), ("10:00", "12:00"), ("13:00", "24:00")])
    ck("空档的秒数是 (b-a)*60", gs[0]["sec"] == 3600)

    gs = F.gaps([row("09:00", "11:00"), row("10:00", "12:00")], 480, 1440, 600)
    ck("两段记录重叠 → 先并成一段，只留前后两截空档",
       [(g["start"], g["end"]) for g in gs]
       == [("08:00", "09:00"), ("12:00", "24:00")])

    gs = F.gaps([row("09:00", "10:00"), row("10:05", "12:00")], 480, 1440, 600)
    ck("中间只断 5 分钟（< 10 分钟）→ 不算空档", all(g["start"] != "10:00" for g in gs))

    gs = F.gaps([row("07:00", "09:30")], 480, 1440, 600)
    ck("记录从统计时间之前就开始了 → 08:00 之前不算空档，08:30 才算",
       gs[0]["start"] == "09:30" and gs[0]["end"] == "24:00")

    gs = F.gaps([row("23:00", "24:00"), row("09:00", "10:00")], 480, 1440, 600)
    ck("记录越过统计时间的尾巴（到 24:00）→ 尾巴这一段不算空档",
       all(g["end"] != "24:00" for g in gs))

    gs = F.gaps([row("09:00", "10:00")], 480, 1440, 600, now_min=15 * 60)
    ck("今天 15:00：最后一个空档只到 15:00（还没到的钟点不是「漏记」）",
       gs[-1]["end"] == "15:00" and gs[-1]["start"] == "10:00")

    gs = F.gaps([row("08:00", None)], 480, 1440, 600, now_min=12 * 60)
    ck("进行中的那条（没有结束时间）算到「现在」，不会把它开始之后的整段报成空档",
       gs == [])

    gs = F.gaps(rows, 480, 1440, 600, skipped=["10:00-12:00"])
    ck("跳过的那一段不再出现", all(F.key(g) != "10:00-12:00" for g in gs))

    gs = F.gaps([], 480, 1440, 600, now_min=8 * 60 + 5)
    ck("一条记录都没有、现在 08:05 → 只报 08:00–08:05（小于 10 分钟 → 不报）",
       gs == [])

    print("\n【三】该不该提醒")
    day = {"rows": rows}

    def at(hh, mm):
        return datetime(2026, 11, 3, hh, mm)

    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 29))
    ck("23:29 还没到 → 不提醒", st["due"] is False and st["remind"] == "23:30")
    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 30))
    ck("23:30 整 → 提醒，并且带着空档", st["due"] is True and len(st["gaps"]) >= 2)
    st = F.status(cfg, TMP, day, "2026-11-02", now=at(23, 30))
    ck("昨天那一页 → 永远不提醒（但空档照样能算出来）",
       st["due"] is False and len(st["gaps"]) >= 2)
    st = F.status(cfg, TMP, {"rows": []}, "2026-11-04", now=at(23, 30))
    ck("未来那一天 → 没有空档，也不提醒", st["gaps"] == [] and st["due"] is False)

    off = dict(cfg, fill_enabled=False)
    st = F.status(off, TMP, day, "2026-11-03", now=at(23, 59))
    ck("开关关了 → 不提醒（但接口照样说得出有几段空着）",
       st["due"] is False and len(st["gaps"]) >= 2)

    st = F.status(dict(cfg, fill_min_gap=180), TMP, day, "2026-11-03", now=at(23, 30))
    ck("最短空档调到 180 分钟 → 只剩 13:00–23:30 那一段",
       [F.key(g) for g in st["gaps"]] == ["13:00-23:30"])

    print("\n【四】跳过 / 补了几段")
    F.patch_state(TMP, "2026-11-03", "skip", "10:00-12:00")
    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 30))
    ck("跳过之后，状态里记得住", "10:00-12:00" in st["skipped"])
    ck("跳过的那一段不再端上来", all(F.key(g) != "10:00-12:00" for g in st["gaps"]))
    F.patch_state(TMP, "2026-11-03", "filled", "08:00-09:00")
    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 30))
    ck("补过一段 → filled +1", st["filled"] == 1)
    F.patch_state(TMP, "2026-11-03", "dismiss", "")
    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 30))
    ck("点了「今天不用了」→ 不再提醒", st["due"] is False and st["dismissed"] is True)
    ck("第二天不受影响（状态是按日期存的）",
       F.status(cfg, TMP, day, "2026-11-04", now=at(23, 30))["dismissed"] is False)
    raw = json.load(open(F.state_path(TMP, "2026-11-03"), encoding="utf-8"))
    ck("落盘的是小整数，不是 True/False（JSON 里好读）",
       raw.get("dismissed") == 1 and raw.get("filled") == 1)

    print("\n【五】设置项")
    for k, v, want in (("fill_time", "23:30", "23:30"),
                       ("fill_time", "9:5", "09:05"),
                       ("day_start", "9", "09:00"),
                       ("day_end", "24:00", "24:00"),
                       ("day_end", "00:00", "00:00")):
        val, err = schema.validate(k, v)
        ck(f"{k} 填「{v}」→ {want}（err={err}）", val == want and err is None)
    val, err = schema.validate("fill_time", "半夜")
    ck("钟点填「半夜」→ 报错，不是默默变成默认值", val is None and err)
    val, err = schema.validate("fill_min_gap", 10)
    ck("最短空档 10 分钟合法", val == 10 and err is None)
    val, err = schema.validate("fill_min_gap", 1)
    ck("最短空档 1 分钟越界（最少 5）", val is None and err)
    cfgfile = json.load(open(os.path.join(ROOT, "config", "config.json"),
                             encoding="utf-8"))
    ck("config.json 里真有这五项（老配置文件不会缺项）",
       all(k in cfgfile for k in ("fill_enabled", "fill_time", "day_start",
                                  "day_end", "fill_min_gap")))
    keys = {f["key"] for f in schema.FIELDS}
    ck("五项都登记在设置项表里（界面才会画出来）",
       {"fill_enabled", "fill_time", "day_start", "day_end",
        "fill_min_gap"} <= keys)
    ck("它们归在「补全提醒」那张卡里",
       all(f.get("group") == "fill" for f in schema.FIELDS
           if f["key"] in ("fill_enabled", "fill_time", "day_start",
                           "day_end", "fill_min_gap")))

    print("\n【六】第二天开机，把昨天欠的补上")

    # 用一个没被前面几节动过的日子当"昨天"
    prev = "2026-10-30"
    day_p = {"rows": rows}

    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("昨天还有没处理的空档 → 算欠账", st["missed"] is True and len(st["gaps"]) >= 2)
    ck("欠账的日子不 due（due 只管今天到没到点）", st["due"] is False)
    st = F.status(cfg, TMP, day, "2026-11-03", now=at(23, 30))
    ck("今天不算欠账（今天走 due 那条路）", st["missed"] is False)

    st = F.status(cfg, TMP, {"rows": []}, prev, now=at(23, 30))
    ck("昨天整天没开机（一条记录都没有）→ 不欠",
       st["missed"] is False)
    # 空档本身照样算得出来（那是一整天），只是"不问他" —— 别把事实藏起来
    ck("……但那天的空档仍然算得出来（一整天一段）",
       len(st["gaps"]) == 1 and st["gaps"][0]["sec"] >= 12 * 3600)

    st = F.status(dict(cfg, fill_enabled=False), TMP, day_p, prev, now=at(23, 30))
    ck("开关关了 → 也不问昨天", st["missed"] is False)

    # ★ 2026-11-06 用户重定的规则：每天一个"补没补"的变量，默认 0；
    #   补完 / 明说「不补了」→ 1；第二天开机只看这个 0/1。
    #   之前「今天不用了」会把第二天那次提醒一起吞掉 —— 11-05 就是这样：
    #   dismissed=1、7 段空档摆着，11-06 开机一声没吭。
    F.dismiss(TMP, prev, is_past=False)          # 当成"那天晚上按的"
    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("昨天按过「今天不用了」→ 仍然算欠（那只是当晚别催）", st["missed"] is True)
    ck("……变量还是 0（没补就是没补）", st["done"] is False)

    F.dismiss(TMP, prev, is_past=True)           # 翻回去按「这段不补了」
    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("给过去的一天按「不补了」→ 变量置 1", st["done"] is True)
    ck("……也就不再欠了", st["missed"] is False)

    F.patch_state(TMP, prev, "undismiss", "")
    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("按「还是补吧」→ 连结清一起撤销，重新算欠",
       st["missed"] is True and st["done"] is False)

    F.patch_state(TMP, prev, "done", "")
    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("变量置 1 → 不欠了", st["missed"] is False and st["done"] is True)
    F.patch_state(TMP, prev, "undismiss", "")

    for g in F.status(cfg, TMP, day_p, prev, now=at(23, 30))["gaps"]:
        F.patch_state(TMP, prev, "skip", F.key(g))
    st = F.status(cfg, TMP, day_p, prev, now=at(23, 30))
    ck("昨天每段都跳过了 → 不欠了（不会第二天再来一遍）",
       st["missed"] is False and st["gaps"] == [])

    # 补完之后变量要真的落盘 —— 靠"空档没了自然不提醒"骗过去，
    # 磁盘上就永远是 0，他自己去翻也看不出这天到底处理完没有
    F.patch_state(TMP, "2026-10-31", "undismiss", "")
    day_q = {"rows": rows}
    ck("空档还在时，算完之后不置 1",
       F.maybe_done(TMP, "2026-10-31",
                    F.status(cfg, TMP, day_q, "2026-10-31")["gaps"], True) is False)
    with open(F.state_path(TMP, "2026-10-31"), encoding="utf-8") as f:
        ck("……文件里没有 done", "done" not in f.read())
    for g in F.status(cfg, TMP, day_q, "2026-10-31")["gaps"]:
        F.patch_state(TMP, "2026-10-31", "skip", F.key(g))
    ck("空档没了 → 落一个 done",
       F.maybe_done(TMP, "2026-10-31",
                    F.status(cfg, TMP, day_q, "2026-10-31")["gaps"], True) is True)
    with open(F.state_path(TMP, "2026-10-31"), encoding="utf-8") as f:
        ck("……文件里写着 1", '"done": 1' in f.read())
    ck("……而且不会重复写",
       F.maybe_done(TMP, "2026-10-31", [], True) is False)
    ck("整天没记录的日子不置 1（没什么可补的）",
       F.maybe_done(TMP, "2026-10-29", [], False) is False)

    # ★ 今天不写 1：傍晚写个 1，晚上又用电脑长出空档，第二天就一句都不问了
    tk = datetime.now().strftime("%Y-%m-%d")
    ck("今天补完，不落 1（今天的账等今天过去再算）",
       F.maybe_done(TMP, tk, [], True) is False)
    ck("……文件里也没写",
       "done" not in open(F.state_path(TMP, tk), encoding="utf-8").read()
       if os.path.exists(F.state_path(TMP, tk)) else True)

    print("\n【七】拿真实一天跑一遍")
    real_cfg = server.load_config()
    data_dir = os.path.join(ROOT, real_cfg["data_dir"])
    day = server.build_day(real_cfg, data_dir, "2026-11-02")
    st = F.status(real_cfg, TMP, day, "2026-11-02", now=at(23, 59))
    ck("有记录的一天算得出空档", len(st["gaps"]) >= 1)
    # 空档和表格上每一行都不许重叠：重叠了就是把"已经记过的"又端上来一遍
    bad = []
    for g in st["gaps"]:
        ga, gb = F.edits.to_min(g["start"]), F.edits.to_min(g["end"])
        for r in day["rows"]:
            a = F.edits.to_min(r["start"])
            b = F.edits.to_min(r["end"] or r["start"])
            if min(gb, b) > max(ga, a):
                bad.append((g["start"] + "-" + g["end"], r["start"] + "-" + r["end"]))
    ck(f"每一段空档都和表格上的行不重叠（{len(st['gaps'])} 段）", not bad)
    ck("空档都落在统计时间里",
       all(F.edits.to_min(g["start"]) >= 480 for g in st["gaps"]))

finally:
    shutil.rmtree(TMP, ignore_errors=True)

# ---- 七、那颗叉只许"收起"，不许等于「今天不用了」（2026-11-06 深夜） ----
#
# 用户 22:44 从托盘菜单手动开了一次补全卡，看了看随手点叉关掉。
# 那一叉写进了 {"dismissed": 1}，当晚 23:30 的正经提醒因此再没出现 ——
# 他 23:33 报的就是「刚刚11:30左下角没有弹窗」。
# 这不是哪天手滑，是「叉 = 今天不用了」这个设计本身会把一次"看看"变成永久的。
#
# 前端是纯 JS，没有测试框架，所以这里做**源码约定**检查：
# 只认「叉号的点击处理里不许出现 fillDismiss」这一条，
# 换个写法（箭头函数、抽成函数）都不会误伤。
print("\n七、叉号只管收起，不等于「今天不用了」")
import re                                                       # noqa: E402

app_js = ""
with open(os.path.join(ROOT, "ui", "static", "app.js"), encoding="utf-8") as f:
    app_js = f.read()

m = re.search(r'x\.addEventListener\(\s*"click"[^;]*;', app_js)
ck("找得到叉号的点击绑定", bool(m))
ck("叉号不写 dismissed（点一下叉不等于今天不补了）",
   m is not None and "fillDismiss" not in m.group(0))
ck("「今天不用了」那颗按钮仍然会写 dismissed",
   'no.addEventListener("click", fillDismiss)' in app_js)
ck("叉号走的是收起（fillCollapse / 小窗直接关）",
   m is not None and "fillCollapse" in m.group(0))

print()
print(f"全部通过（共 {OK} 项）")
