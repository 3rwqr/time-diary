# -*- coding: utf-8 -*-
"""小碎片并进相邻那条的自测。

    python tests/test_absorb.py

为什么要这个测试（2026-11-05，用户原话 + 截图）：
    「这个结束时间和下一个开始时间离得近想自动合并，有地方设置中能改吗」
    截图那两行是：

        19:01 – 19:02   用Edge上网   2 分
        19:03 – 19:46   看番         43 分

    他以为要靠"合并间隔"那个设置，其实那个设置只拼**同一个程序**。
    跨程序的一两分钟碎片，前三级合并（merge_fragments / group_episodes /
    merge_same_episodes）都碰不到它，于是孤零零占一行。

    这一级（ui/server.py 的 absorb_small）专门处理它，判据抄 ActivityWatch
    的 flood()：只延伸相邻那条、超过阈值宁可不动。

测这些东西：
  一 用户那条真事：19:02 那条被后一条吃掉，前后严丝合缝
  二 时长是相加，不是拿跨度充数
  三 合计一分不变（只动显示）
  四 并进后面那条，不是前面（前后才严丝合缝）
  五 后面太远 → 退回并进前面
  六 前后都远 → 原样留着
  七 时段行（边A边B）能收留别人，但它自己不会被并掉
  八 手记不并掉、也不收留
  九 挂了说明的行不并
  十 间隔超过合并间隔（5 分钟）就不敢并 —— 单位陷阱，2026-11-05 踩过
  十一 连续两条小碎片一起并进后面那条
  十二 末尾的小碎片并进前一条
  十三 开头的小碎片并进后一条
  十四 正好等于阈值不并（小于才并）
  十五 正在进行的行不参与
  十六 absorb_sec = 0 → 一行都不动（设置里关掉的样子）
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.server as S      # noqa: E402

OK = 0
ABSORB = 180       # 3 分钟
GAP = 300          # 5 分钟，和默认 merge_gap_sec 一致


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


def row(sid, app, start, end, sec=None, **kw):
    """造一行，字段和 build_day 里那些一致。sec 不给就按起止算。"""
    if sec is None:
        h1, m1 = [int(x) for x in start.split(":")]
        h2, m2 = [int(x) for x in end.split(":")]
        sec = ((h2 * 60 + m2) - (h1 * 60 + m1)) * 60
    r = {"key": sid, "app": app, "exe": app, "start": start, "end": end,
         "sec": sec, "sids": [sid], "ongoing": False, "details": []}
    r.update(kw)
    return r


def show(rows):
    return [f'{r["start"]}-{r["end"]}({r["sec"]}){r["app"]}' for r in rows]


# ---------------------------------------------------------------- 一 ~ 四
print("一、用户截图那一条：19:02 那条被后一条吃掉")
rows = [
    row("a", "吃晚饭", "18:35", "19:01", manual=True),
    row("b", "用Edge上网", "19:01", "19:02", sec=95),
    row("c", "看番", "19:03", "19:46", sec=2580),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("少了一行（3 → 2）", len(out) == 2, show(out))
ck("2 分那条没了", not any(r["app"] == "用Edge上网" for r in out), show(out))
ck("看番的开始提到 19:01", out[1]["start"] == "19:01", show(out))
ck("吃晚饭的结束没变（19:01）", out[0]["end"] == "19:01", show(out))
ck("★ 前后严丝合缝：前一条结束 = 后一条开始",
   out[0]["end"] == out[1]["start"], show(out))
ck("时长是相加：2580 + 95 = 2675", out[1]["sec"] == 2675, out[1]["sec"])
ck("不是拿跨度充数（19:01–19:46 跨度 2700）", out[1]["sec"] != 2700)
ck("两条原始记录都记在它名下", sorted(out[1]["sids"]) == ["b", "c"], out[1]["sids"])

print("二、并进前面时，前一条的结束往后挪")
rows = [
    row("a", "刷短视频", "15:02", "15:30", sec=1702),
    row("b", "用WorkBuddy", "15:30", "15:32", sec=77),
    row("c", "写Word", "17:03", "17:12", sec=518),      # 隔一个半小时，太远
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("少了一行", len(out) == 2, show(out))
ck("并进了前一条", out[0]["end"] == "15:32", show(out))
ck("前一条时长相加 1702+77", out[0]["sec"] == 1779, out[0]["sec"])

print("三、前后都远：原样留着（不许把行拉成几小时）")
rows = [
    row("a", "刷短视频", "12:00", "12:30", sec=1800),
    row("b", "用Edge上网", "15:00", "15:01", sec=60),
    row("c", "看番", "18:00", "19:00", sec=3600),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("三行都还在", len(out) == 3, show(out))
ck("谁都没被拉长", show(out)[0].startswith("12:00-12:30"), show(out))

print("四、时段行能收留别人，但它自己不会被并掉")
ep = row("e", "边玩肉鸽游戏边用WorkBuddy", "17:28", "18:26", sec=3511,
         episode=True, parts=[{"app": "玩肉鸽游戏", "sec": 3000},
                              {"app": "用WorkBuddy", "sec": 511}])
rows = [
    row("a", "用WorkBuddy", "16:57", "17:26", sec=1682),
    row("b", "用WorkBuddy", "17:26", "17:28", sec=112),
    ep,
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("少了一行", len(out) == 2, show(out))
ck("时段行收留了它，开始提到 17:26", out[1]["start"] == "17:26", show(out))
ck("时段行时长相加 3511+112", out[1]["sec"] == 3623, out[1]["sec"])
ck("分项也跟着长（用WorkBuddy 511+112）",
   next(p["sec"] for p in out[1]["parts"] if p["app"] == "用WorkBuddy") == 623,
   out[1]["parts"])
ck("分项加起来等于时长",
   sum(p["sec"] for p in out[1]["parts"]) == out[1]["sec"], out[1]["parts"])

print("五、手记不并掉，也不当收留别人的东家")
rows = [
    row("a", "看番", "19:00", "19:30", sec=1800),
    row("b", "吃晚饭", "19:30", "19:31", sec=60, manual=True),
    row("c", "看番", "19:31", "20:00", sec=1740),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("手记还在", any(r.get("manual") for r in out), show(out))
ck("手记的起止没被改", next(r for r in out if r.get("manual"))["end"] == "19:31",
   show(out))

print("六、挂了说明的行不并（并进去那句话就没地方显示）")
rows = [
    row("a", "看番", "19:00", "19:30", sec=1800),
    row("b", "用Edge上网", "19:30", "19:31", sec=60, note="在查显卡价格"),
    row("c", "看番", "19:31", "20:00", sec=1740),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("有说明那条还在", any(r.get("note") for r in out), show(out))

print("七、★ 单位陷阱：间隔 29 分钟绝不许并（to_min 给分钟，阈值是秒）")
rows = [
    row("a", "刷短视频", "15:02", "15:30", sec=1702),
    row("b", "用WorkBuddy", "15:30", "15:32", sec=77),
    row("c", "用WorkBuddy", "16:01", "17:03", sec=3734),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("没有并进 29 分钟外那条", out[-1]["start"] == "16:01", show(out))
ck("并进了紧挨着的前一条", out[0]["end"] == "15:32", show(out))

print("八、连续两条小碎片一起并进后面那条")
rows = [
    row("a", "吃晚饭", "18:00", "19:00", sec=3600, manual=True),
    row("b", "用Edge上网", "19:00", "19:01", sec=60),
    row("c", "豆包", "19:01", "19:02", sec=60),
    row("d", "看番", "19:03", "19:46", sec=2580),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("4 行 → 2 行", len(out) == 2, show(out))
ck("看番从 19:00 开始", out[-1]["start"] == "19:00", show(out))
ck("时长 2580+60+60", out[-1]["sec"] == 2700, out[-1]["sec"])

print("九、末尾的小碎片并进前一条")
rows = [
    row("a", "看番", "19:00", "20:00", sec=3600),
    row("b", "用Edge上网", "20:00", "20:02", sec=120),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("并成一条", len(out) == 1, show(out))
ck("结束延到 20:02", out[0]["end"] == "20:02", show(out))

print("十、开头的小碎片并进后一条")
rows = [
    row("a", "用Edge上网", "08:00", "08:02", sec=120),
    row("b", "看番", "08:02", "09:00", sec=3480),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("并成一条", len(out) == 1, show(out))
ck("开始保持 08:00", out[0]["start"] == "08:00", show(out))

print("十一、正好等于阈值不并（小于才并）")
rows = [
    row("a", "吃晚饭", "18:00", "19:00", sec=3600, manual=True),
    row("b", "用Edge上网", "19:00", "19:03", sec=180),
    row("c", "看番", "19:03", "19:46", sec=2580),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("180 秒那一行还在", len(out) == 3, show(out))

print("十二、正在进行的行不参与（没有结束时间）")
rows = [
    row("a", "看番", "19:00", "19:30", sec=1800),
    row("b", "用Edge上网", "19:30", "19:31", sec=60, ongoing=True),
]
out = S.absorb_small([dict(r) for r in rows], ABSORB, GAP)
ck("进行中的那条没被吃掉", len(out) == 2, show(out))

print("十三、absorb_sec = 0 → 一行都不动")
rows = [
    row("a", "吃晚饭", "18:35", "19:01", sec=1560, manual=True),
    row("b", "用Edge上网", "19:01", "19:02", sec=60),
    row("c", "看番", "19:03", "19:46", sec=2580),
]
out = S.absorb_small([dict(r) for r in rows], 0, GAP)
ck("三行都在", len(out) == 3, show(out))
ck("起止一个字没改", show(out) == ["18:35-19:01(1560)吃晚饭",
                                   "19:01-19:02(60)用Edge上网",
                                   "19:03-19:46(2580)看番"], show(out))

print("十五、★ 被包在长行肚子里的小段（2026-11-08，玩单机游戏 里那 5 分钟 视频网站）")
# 上一级把同一个程序拼成了一条跨全程的长行，中间那几段别的程序被它**包在肚子里**：
# 起止一看就是"倒着的"（前后两条之间没有空，是负数），靠 gap 判断一条都走不通。
# 这种只能认「整段落在里面」，并进去时起止一个都不许动 —— 拿"提前到它的开始"去折，
# 13020 秒（3 小时 37 分）会当场缩成 1 小时。
from datetime import datetime as _dt      # noqa: E402


def _b(s, e, d1="2026-11-07", d2="2026-11-07"):
    return (_dt.fromisoformat(f"{d1}T{s}"), _dt.fromisoformat(f"{d2}T{e}"))


big = row("a", "玩单机游戏", "21:05", "00:42", sec=13020)
big["_b"] = _b("21:05:04", "00:42:55", "2026-11-07", "2026-11-08")
s1 = row("b", "看视频", "22:23", "22:23", sec=47)
s1["_b"] = _b("22:23:04", "22:23:51")
s2 = row("c", "看视频", "22:30", "22:30", sec=104)
s2["_b"] = _b("22:30:08", "22:30:57")
s3 = row("d", "看视频", "22:40", "22:42", sec=150)
s3["_b"] = _b("22:40:26", "22:42:56")
out = S.absorb_small([dict(big), dict(s1), dict(s2), dict(s3)], 600, GAP)
ck("4 行并成 1 行", len(out) == 1, show(out))
ck("★ 开始没被拽到 22:23（还是 21:05）", out[0]["start"] == "21:05", show(out))
ck("结束还是 00:42", out[0]["end"] == "00:42", show(out))
ck("时长 = 13020 + 47 + 104 + 150", out[0]["sec"] == 13321, out[0]["sec"])

print("十六、真数据上：开与关，合计一分不差（只动显示，不动账）")
try:
    base = S.load_config()
    dd = os.path.join(S.ROOT, base["data_dir"])
    days = sorted(f[:-6] for f in os.listdir(dd)
                  if f.startswith("2026-") and f.endswith(".jsonl"))
except (OSError, KeyError):
    days = []
if not days:
    print("  （没有 data/*.jsonl，跳过）")
else:
    bad = []
    for d in days:
        t0 = S.build_day({**base, "absorb_sec": 0}, dd, d)["total"]
        t1 = S.build_day({**base, "absorb_sec": 180}, dd, d)["total"]
        if t0 != t1:
            bad.append((d, t0, t1))
    ck(f"扫了 {len(days)} 天，合计都一模一样", not bad, bad)

print("十七、★ 墙排在碎片**前面**、中间还隔着一条小行（2026-11-09 用户问的那四张卡）")
# 用户截图：11-08 晚上四张一模一样「在视频网站看 1 分」的卡。它们其实是真记录 ——
# 玩塔防游戏时切出去看了 33/53/36/34 秒 视频网站，又切回来。
#
# 为什么不吸收：这些行的排列顺序是
#     21:41–00:40  玩塔防游戏      ← 横跨两个多小时的墙
#     21:41–21:44  在Edge上看…     ← 同一分钟开始，短的排在墙**后面**
#     21:54          在视频网站看 33 秒
# 碎片紧邻的上一行是那条 1.1 分钟的小行，包不住它 —— 而真正包住它的墙
# 在更前面一格。老代码只拿 out[-1] 判 inside，于是四条各自独立成行。
#
# ★ 这条测试盯的正是"从后往前扫"：紧邻的上一行**故意**放一条包不住它的小行。
wall = row("a", "玩塔防游戏", "21:41", "00:40", sec=9632)
wall["_b"] = _b("21:41:18", "00:40:00", "2026-11-08", "2026-11-09")
近 = row("b", "在Edge上看时间日记", "21:41", "21:44", sec=67)
近["_b"] = _b("21:41:58", "21:44:10", "2026-11-08", "2026-11-08")
近["episode"] = True          # 时段行，自己不当碎片，但会挡住"紧邻"这条路
近["parts"] = [{"app": "用Edge上网", "sec": 34}, {"app": "用WorkBuddy", "sec": 33}]
f1 = row("c", "在视频网站看", "21:54", "21:54", sec=33)
f1["_b"] = _b("21:54:09", "21:54:42", "2026-11-08", "2026-11-08")
f1["details"] = ["三国杀up锐评新三国178"]
f2 = row("d", "在视频网站看", "22:28", "22:29", sec=53)
f2["_b"] = _b("22:28:42", "22:29:35", "2026-11-08", "2026-11-08")
f2["details"] = ["三国杀up锐评新三国178"]
out = S.absorb_small([dict(wall), dict(近), dict(f1), dict(f2)], 600, GAP)
ck("四条并成一条（4 → 1）", len(out) == 1, show(out))
ck("★ 墙还在、开始没被拽到 21:54", out[0]["start"] == "21:41", show(out))
ck("墙的结束没变", out[0]["end"] == "00:40", show(out))
ck("秒数 = 9632 + 33 + 53 + 67（概括按 parts 加）", out[0]["sec"] == 9785, out[0]["sec"])
ck("碎片的内容留下去了（悬停还能看见去过 视频网站）",
   any("三国杀" in d for d in out[0]["details"]), out[0]["details"])
ck("三条的 sid 都记在墙名下（删/改还落得到）",
   sorted(out[0]["sids"]) == ["a", "b", "c", "d"], out[0]["sids"])

print("十八、★ 概括里含墙自己那些段时，不许重复加（不然合计虚高）")
# 时段行把「A、B 来回切」分开记账，它的 parts 里可能也有墙自己那些段。
# 按 sec 整个加就是重复 —— 用户最恨那种"数字虚高"，所以逐 part 比。
wall2 = row("a", "玩游戏", "20:00", "22:00", sec=6600)
wall2["_b"] = _b("20:00:00", "22:00:00", "2026-11-08", "2026-11-08")
ep = row("b", "玩游戏、看视频来回切", "20:30", "20:33", sec=120)
ep["_b"] = _b("20:30:00", "20:33:00", "2026-11-08", "2026-11-08")
ep["episode"] = True
ep["parts"] = [{"app": "玩游戏", "sec": 70}, {"app": "看视频", "sec": 50}]
out = S.absorb_small([dict(wall2), dict(ep)], 600, GAP)
ck("并成一条", len(out) == 1, show(out))
ck("★ 只加不属于宿主的那 50 秒（6600 + 50 = 6650，不是 6720）",
   out[0]["sec"] == 6650, out[0]["sec"])

print("十九、★ 碎片压在墙的尾巴上（开始比墙的结束还早）—— 11-12 那张「看视频 1 分」")
# 用户 2026-11-13 发截图：11-12 表格最下面孤零零一张「看视频 1 分」，配一句
# 「我不是设置太短不写上去了吗」。实际数据是：
#     20:13–00:20  games（三段拼成一条，中间切过两次 视频网站）
#     00:17–00:21  看视频（00:17:15 那 44 秒 + 00:20:27 那 44 秒，
#                   两段只隔 148 秒，不到 merge_gap_sec，被拼成一条）
# 后一条的开始（00:17）比前一条的结束（00:20）**还早**：墙已经把它开头那
# 44 秒盖在肚子里了，只有最后 44 秒露在门外。旧判据只认 0 ≤ gap，
# 算出来 -180 秒 → 判成"离得远" → 这 1.5 分钟留成了一行。
wall4 = row("a", "games", "20:13", "00:20", sec=16775)
wall4["_b"] = _b("20:13:00", "00:20:25", "2026-11-12", "2026-11-13")
tail = row("b", "看视频", "00:17", "00:21", sec=88)
tail["_b"] = _b("00:17:15", "00:21:11", "2026-11-13", "2026-11-13")
out = S.absorb_small([dict(wall4), dict(tail)], 600, GAP)
ck("两张卡并成一张", len(out) == 1, show(out))
ck("★ 开始还是 20:13（没被 00:17 拽回去）", out[0]["start"] == "20:13", show(out))
ck("结束伸到 00:21", out[0]["end"] == "00:21", show(out))
ck("秒数相加 16775 + 88", out[0]["sec"] == 16863, out[0]["sec"])

print("二十、★ 中间隔着半小时的两条，不许被离谱的负缝隙说成叠着（10-28 那天）")
# 零长行（起止同一秒）没有 _b，只能退回 HH:MM 相减。23:59 → 00:31 按钟点
# 减出来是 -23.5 小时，看着像"叠得死死的"，于是 23:56 那条和 00:31 那条
# 被粘成了一条 23:56–00:41。跨午夜得补一天回来，而且负的一侧要有下界。
a = row("a", "用WorkBuddy", "23:56", "23:58", sec=149)
a["_b"] = _b("23:56:27", "23:58:56", "2026-10-28", "2026-10-28")
z = row("b", "看番", "23:57", "23:57", sec=0)        # 零长行，故意不给 _b
e = row("c", "边看视频边用WorkBuddy", "00:31", "00:41", sec=608)
e["_b"] = _b("00:31:33", "00:41:41", "2026-10-29", "2026-10-29")
e["episode"] = True
e["parts"] = [{"app": "看视频", "sec": 330}, {"app": "用WorkBuddy", "sec": 278}]
out = S.absorb_small([dict(a), dict(z), dict(e)], 600, GAP)
ck("隔了半个多小时 → 还是两行", len(out) == 2, show(out))
ck("★ 后面那条的开始没被拽到 23:56", out[-1]["start"] == "00:31", show(out))

print(f"\n=== {OK} 项通过，0 项失败 ===")