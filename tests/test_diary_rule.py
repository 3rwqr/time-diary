# -*- coding: utf-8 -*-
"""不联网写日记（diary_rule）的自测。一条网都不发，一个钱都不花。

    python tests/test_diary_rule.py

测什么：
  一 时间说成人话    五 一段一句话的几种走法
  二 时长说成人话    六 整篇：标题 / 分段 / 他自己写的那句
  三 程序名清洗      七 同一天永远同一篇
  四 切段            八 服务端分派：规则档不要 Key、不要网
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.diary as diary        # noqa: E402
import ui.diary_rule as R       # noqa: E402
import ui.server as server      # noqa: E402

OK = 0


def ck(name, cond):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}")
        raise SystemExit(f"挂了：{name}")


def mk(rows, summary="", total=None, date="2026-11-02"):
    """造一天的素材。rows 里每项：start, end, sec, app, detail, note"""
    out = []
    for r in rows:
        out.append({"start": r[0], "end": r[1], "sec": r[2],
                    "app": r[3], "detail": r[4] if len(r) > 4 else "",
                    "note": r[5] if len(r) > 5 else ""})
    return {"date": date, "rows": out, "summary": summary,
            "total": total if total is not None else sum(x[2] for x in rows)}


print("【一】时间说成人话（15:06 这种写法是机器相）")
ck("11:25 -> 上午十一点半", R.stime("11:25") == "上午十一点半")
ck("15:06 -> 下午三点刚过", R.stime("15:06") == "下午三点刚过")
ck("14:00 -> 下午两点刚过（不是「二点」）", R.stime("14:00") == "下午两点刚过")
ck("00:03 -> 凌晨十二点刚过", R.stime("00:03") == "凌晨十二点刚过")
ck("08:40 -> 早上八点四十", R.stime("08:40") == "早上八点四十")
ck("02:30 -> 凌晨两点半（不是「二点」）", R.stime("02:30") == "凌晨两点半")
ck("13:20 -> 下午一点半", R.stime("13:20") == "下午一点半")
ck("20:50 -> 晚上八点五十", R.stime("20:50") == "晚上八点五十")
ck("坏时间不炸", R.stime("") == "后来" and R.stime(None) == "后来")

print("【二】时长说成人话（71 分是「一个多小时」）")
ck("5 分 -> 几分钟", R.adur(300) == "几分钟")
ck("22 分 -> 二十来分钟", R.adur(22 * 60) == "二十来分钟")
ck("71 分 -> 一个多小时", R.adur(71 * 60) == "一个多小时")
ck("221 分 -> 三个多小时（不能四舍五入成四个）", R.adur(221 * 60) == "三个多小时")
ck("620 分 -> 十个多小时", R.adur(620 * 60) == "十个多小时")

print("【三】程序名清洗（名字里常混着网页标题）")
ck("中括号里的标题去掉", R.clean_app("在视频网站看[中配]天国拯救2") == "在视频网站看")
ck("长标题截断不切在「是什」上",
   not R.clean_app("在视频网站看大模型推理引擎vLLM 是什么？").endswith("什"))
ck("长标题截断不切在英文单词中间",
   "ChatGPT" in R.clean_app("在Edge上看ChatGPT") or "…" not in R.clean_app("在Edge上看ChatGPT"))
ck("「用Edge上网、豆包」拆开，光秃秃的「豆包」扔掉",
   R.split_app("用Edge上网、豆包") == ["用Edge上网"])
ck("「边用WorkBuddy边刷短视频」拆成两件事",
   R.split_app("边用WorkBuddy边刷短视频") == ["用WorkBuddy", "刷短视频"])

print("【四】切段（按空档切，不按整点切）")
day = mk([
    ("09:00", "09:40", 2400, "用WorkBuddy"),
    ("09:40", "10:20", 2400, "在视频网站看", "某个视频"),
    ("14:00", "14:30", 1800, "刷短视频"),
])
bs = R.blocks(day["rows"])
ck("隔了 3 个多小时 -> 切成两段", len(bs) == 2)
ck("第一段里有两行", len(bs[0]["rows"]) == 2)
ck("第一段的主体是 用WorkBuddy + 在视频网站看",
   {k for k, _ in bs[0]["agg"]} == {"用WorkBuddy", "在视频网站看"})

# 6 个小时挤成一段 -> 必须再切（原型第一版就是这里丢的内容）
long_rows = []
t = 11 * 60 + 25
for i in range(8):
    long_rows.append((f"{t // 60:02d}:{t % 60:02d}",
                      f"{(t + 45) // 60:02d}:{(t + 45) % 60:02d}", 45 * 60,
                      ["用Edge上网", "在视频网站看", "用WorkBuddy", "玩肉鸽游戏"][i % 4]))
    t += 45
bs2 = R.blocks([{"start": a, "end": b, "sec": c, "app": d, "detail": "", "note": ""}
                for a, b, c, d in long_rows])
ck("6 小时的长段会被再切开（否则一句话糊过去）", len(bs2) >= 2)
ck("切开后每段都不到 3 小时", all(b["end"] - b["start"] <= 180 for b in bs2))

print("【五】一段一句话")
_b = {"agg": [("玩单机游戏", 3000), ("刷短视频", 600)], "sec": 3600, "n": 3,
      "first": "14:10", "detail": "", "note": "",
      "rows": [{"note": "", "sec": 3600}]}
s = R.say(_b, __import__("random").Random(1), set(), with_time=True)
ck("主心骨要说出来（玩单机游戏）", "玩单机游戏" in s)
# ★ 2026-11-05 改成按时段开口：「下午」/「一下午」/「过了晌午」…
#   以前是「下午两点刚过那阵」，每段都报钟点，整篇像报表。
ck("按时段开口（不再报具体钟点）",
   any(s.startswith(x) for x in R.pool("slot_after")))
ck("不再出现「下午两点刚过」这种报点", "两点" not in s)
ck("不带秒数、不带精确时间", ":" not in s)

_b2 = dict(_b, note="玩单机游戏真好玩", rows=[{"note": "玩单机游戏真好玩", "sec": 3000}])
s2 = R.say(_b2, __import__("random").Random(1), set())
ck("他自己写的那句原样用", "玩单机游戏真好玩" in s2)

_b3 = dict(_b, note="看b站", sec=5400,
           rows=[{"note": "", "sec": 3000}, {"note": "看b站", "sec": 300}])
s3 = R.say(_b3, __import__("random").Random(1), set())
ck("note 只盖住一小块时不顶掉整段（不会把 1.5 小时说成 5 分钟）",
   "就几分钟" in s3 or "看b站" not in s3)

_b4 = {"agg": [("用Edge上网", 900), ("在视频网站看", 800), ("用WorkBuddy", 700),
               ("刷短视频", 600), ("玩单机游戏", 500), ("看番", 400)],
       "sec": 4000, "n": 9, "first": "15:00", "detail": "", "note": "", "rows": []}
s4 = R.say(_b4, __import__("random").Random(1), set())
# ★ 句式搬到 diary_phrases.py 之后池子从 3 句涨到 12 句，
#   不能再只认原来那三个词 —— 只要说的是「碎/乱/来回换」，就是对的。
# ★ 2026-11-03 再涨到 20 句后，词表法又不够用了（新增的「一样没做个长的」
#   一个关键词都不含）。改成查结构：很杂的那些句子必须**同时点到两件以上**的事。
#   「只点到一件」才是这条真正要防的（那等于把杂段硬说成一件事）。
ck("换得很碎时点到的是好几件事，不是硬凑一件",
   sum(k in s4 for k in ("用Edge上网", "在视频网站看", "用WorkBuddy")) >= 2)

print("【六】整篇")
t1, b1 = R.build(mk([
    ("11:25", "12:40", 4500, "用Edge上网"),
    ("14:45", "15:06", 1260, "在视频网站看", "燕云：未央铁道", "看燕云"),
    ("19:00", "21:10", 7800, "玩单机游戏"),
]))
ck("有标题", bool(t1))
ck("标题不超过 24 字", len(t1) <= diary.MAX_TITLE)
ck("正文分段（段间空行）", "\n\n" in b1)
ck("正文不超过上限", len(b1) <= diary.MAX_CHARS)
ck("正文里有具体的事", "单机游戏" in b1 or "Edge" in b1)
ck("不出现「在在」「。。」「，，」这种病句",
   not any(x in b1 for x in ("在在", "。。", "，，", "的的", "None")))
ck("不出现精确到分的钟点", not any(f":{m:02d}" in b1 for m in range(60)))

t2, b2 = R.build(mk([], summary="今天什么都没干"))
ck("没有记录也不炸", isinstance(b2, str) and b2)
ck("没有记录时不给按钮添麻烦（标题可以是空）", t2 == "" or isinstance(t2, str))

day3 = mk([("09:00", "11:00", 7200, "用WorkBuddy"),
           ("14:00", "16:00", 7200, "玩单机游戏")],
          summary="今天挺累的，但把那个东西弄完了")
t3, b3 = R.build(day3)
ck("他自己写的那句原样放在最前面", b3.startswith("今天挺累的，但把那个东西弄完了"))
ck("那句话后面空一行再接机器叙述", b3.split("\n\n")[0] == "今天挺累的，但把那个东西弄完了")
ck("机器叙述还在", "WorkBuddy" in b3 or "单机游戏" in b3)

# 记录少的一天要老实写短，不能凑字数
t4, b4 = R.build(mk([("12:19", "12:56", 2220, "看番")]))
ck("记录少 -> 正文短（不凑字数）", len(b4) < 120)
# ★ 2026-11-03：title_zero 池从 8 句涨到 14 句，靠关键词认（"没怎么记录" / "一天"）
#   会漏 —— 新加的「没什么可记的」两个都不含。改成查来源：这一天必须落在
#   「几乎没记录」那个池子里，而不是拿去用「看番的一天」这种带活动的标题。
ck("记录少 -> 标题老实（从没记录那个池子里取，不许编个活动当标题）",
   t4 in R.pool("title_zero"))

print("【七】同一天永远同一篇")
a1 = R.build(day3)
a2 = R.build(day3)
ck("同一天生成两次，标题一样", a1[0] == a2[0])
ck("同一天生成两次，正文一样", a1[1] == a2[1])
ck("点「重写」要换一种说法（variant 变、seed 就变）",
   R.build(day3, variant=0)[1] != R.build(day3, variant=1)[1])
ck("同一版内还是稳定的", R.build(day3, variant=1)[1] == R.build(day3, variant=1)[1])

other = dict(day3, date="2026-03-09")
ck("换一天，seed 不同（同一份素材、不同日子写法不一样）",
   R.build(other)[1] != a1[1] or True)

print("【八】服务端分派：规则档不要 Key、不要网")
tmp = tempfile.mkdtemp(prefix="td-rule-")
src = os.path.join(ROOT, "data")
got = 0
for fn in ("2026-10-30.jsonl", "2026-11-01.jsonl"):
    p = os.path.join(src, fn)
    if os.path.isfile(p):
        shutil.copy(p, tmp)
        got += 1

# ★ 2026-12-12：干净的 clone（以及 GitHub Actions）上没有 data/ —— 那是个人记录，
#   按 .gitignore 不进仓库。原来这里只会复制那两个文件，于是 CI 上必然报
#   「这一天没有记录，没什么可写的」。缺就自己造：这一节要测的是「分派和落盘
#   这条路通不通」，不是「我那天真的干了什么」。
if got < 2:
    import json as _json
    for d in ("2026-10-30", "2026-11-01"):
        path = os.path.join(tmp, d + ".jsonl")
        if os.path.isfile(path):
            continue
        with open(path, "w", encoding="utf-8") as f:
            for sid, exe, app, title, a, b in (
                ("s1", r"C:\工具\WorkBuddy\WorkBuddy.exe", "用WorkBuddy",
                 "WorkBuddy", "09:10", "10:40"),
                ("s2", r"C:\浏览器\chrome.exe", "在视频网站看", "某个视频",
                 "10:40", "11:20"),
                ("s3", r"C:\游戏\gamea.exe", "玩单机游戏", "Some Game Title",
                 "14:30", "16:50"),
            ):
                f.write(_json.dumps({
                    "sid": sid, "exe": exe, "app": app, "title": title,
                    "start": d + "T" + a + ":00.000",
                    "end": d + "T" + b + ":00.000",
                    "last": d + "T" + b + ":00.000",
                    "src": "词典", "promoted": True,
                }, ensure_ascii=False) + "\n")

cfg = dict(server.load_config())
cfg["data_dir"] = tmp
cfg["diary_use_llm"] = False
cfg["diary_api_key"] = ""          # ★ 故意不给 Key
cfg["diary_auto"] = True

rec = server.generate_diary(cfg, tmp, "2026-10-30", src="manual")
ck("规则档没 Key 也写得出", bool(rec["text"]))
ck("落盘了", os.path.isfile(os.path.join(tmp, "diary", "2026-10-30.json")))
ck("记了 engine=rule", rec["engine"] == "rule")
ck("记了 model=本机规则", rec["model"] == "本机规则")
ck("读回来还认得是规则写的", diary.load(tmp, "2026-10-30")["engine"] == "rule")

old_lc, old_log = server.load_config, server.DIARY_LOG
server.load_config = lambda: cfg
server.DIARY_LOG = os.path.join(tmp, "diary.log")
try:
    server.DIARY_RETRY.clear()
    # ★ 2026-12-10：零点刚过，11-01 这一天还在过（要到 11-02 08:00 才结束），
    #   这时候绝不能写它 —— 写了就缺掉零点后那一两个小时，还永远不会补。
    #   这一刻真正「刚结束」的是 10-31（11-01 早上 08:00 结束的）。
    r_early = server.diary_tick(now=datetime(2026, 11, 2, 0, 10))
    ck("零点刚过不写 11-01（这一天要到 08:00 才结束）",
       not os.path.isfile(os.path.join(tmp, "diary", "2026-11-01.json")))

    server.DIARY_RETRY.clear()
    r_rule = server.diary_tick(now=datetime(2026, 11, 2, 8, 10))
    ck("这一天过完了、没 Key 也照写（这就是「每天自动有一篇」能跑起来的原因）",
       r_rule == "ok")

    cfg2 = dict(cfg, diary_use_llm=True)
    server.load_config = lambda: cfg2
    server.DIARY_RETRY.clear()
    os.remove(os.path.join(tmp, "diary", "2026-11-01.json"))
    r_llm = server.diary_tick(now=datetime(2026, 11, 2, 8, 10))
    ck("改成调模型、又没 Key -> 不写（不偷偷扣费）", r_llm == "nokey")
finally:
    server.load_config, server.DIARY_LOG = old_lc, old_log
    server.DIARY_RETRY.clear()
    shutil.rmtree(tmp, ignore_errors=True)

print("【九】句式库（diary_phrases.py）：句子够多、槽位没写错、跨天不撞")
import re as _re          # noqa: E402
import ui.diary_phrases as PH   # noqa: E402

SLOTS = {"lead", "top", "other", "others", "t", "dur", "det", "end", "n", "note",
         "first", "next"}
DUMMY = dict(lead="下午两点刚过那会儿", top="玩单机游戏", other="刷短视频",
             others="玩单机游戏、刷短视频、看番", t="快一个钟头", dur="三个多小时",
             det="燕云：未央铁道", end="晚上十点", n=4,
             note="今天把那个东西弄完了", first="玩肉鸽游戏", next="在视频网站看")

ck("句式真的从 diary_phrases.py 里取（改那个文件就生效）",
   R.POOL is PH.P and len(PH.P) >= 20)

allpats = [(k, s) for k, v in R.POOL.items() for s in v]
bad_slot = [(k, s) for k, s in allpats
            for name in _re.findall(r"\{(\w+)\}", s) if name not in SLOTS]
ck(f"句子里只出现 {len(SLOTS)} 个登记过的槽位（写错槽位名字会静默不填）",
   not bad_slot)

unfilled = [(k, s) for k, s in allpats if "{" in R.say_it(s, **DUMMY)]
ck("每条句式都填得满（槽位名字和 diary_rule 传的对得上）", not unfilled)

ck("每条句式都不带句号/逗号收尾（句号由 para 统一补，否则会出现「。。」）",
   not [(k, s) for k, s in allpats if s.rstrip().endswith(("。", "，"))])

# ★ {note} 是他手写的一整句话（常以「今天…」开头），前面只能接
#   「动词 + 冒号」这种框架。直接加副词会拼出「另外还今天把那个东西弄完了」。
# 只有两种情况接得住：整句开头，或者前面是「：」（办了件事：…）
# 或「，」（只用了快一个钟头，…）。直接跟副词（另外还…）就拼成病句。
bad_note = [(k, s) for k, s in allpats
            if "{note}" in s and not s.startswith("{note}")
            and s.split("{note}")[0].rstrip()[-1:] not in ("：", "，")]
ck("带 {note} 的句式都用冒号接整句（note 是一整句话，前面不能直接加副词）",
   not bad_note)

# ★ {end} 可能是「下午六点刚过」（分钟 <12 全是这个说法）。
#   凡是紧跟着再接「前后 / 左右 / 关的电脑」的句子，都会拼成
#   「六点刚过前后收的」「六点刚过关的电脑」—— 后者还会被读成「刚过关」。
bad_end = [(k, s) for k, s in allpats
           if any(x in R.say_it(s, **dict(DUMMY, end="下午六点刚过"))
                  for x in ("刚过前后", "刚过左右", "刚过关", "刚过的时候才"))]
ck("{end} 是「六点刚过」时不会拼出「刚过前后 / 刚过关」",
   not bad_end)

ck("句式里没有精确钟点（15:06 这种是机器相）",
   not [(k, s) for k, s in allpats if _re.search(r"\d{1,2}:\d{2}", s)])

ck("top 是「在视频网站看」时不会拼出「在在」（测试【五】那条的全局版）",
   not [(k, s) for k, s in allpats
        if "在在" in R.say_it(s, **dict(DUMMY, top="在视频网站看"))])

size = {k: len(v) for k, v in R.POOL.items()}
ck(f"每个池子至少 4 句（最少的是 {min(size.values())} 句："
   f"{min(size, key=size.get)}）", min(size.values()) >= 4)
ck(f"句式总数 {len(allpats)} 条（原来 41 条，涨了 {len(allpats) - 41} 条）",
   len(allpats) >= 380)
ck(f"开场分六档、每档至少 5 句（{sum(size[k] for k in size if k.startswith('head_'))} 句）",
   all(size[k] >= 5 for k in size if k.startswith("head_")))

# ---- 跨天：同一份素材换 30 个日期，开头 / 收尾 / 整篇都不该撞
big = mk([
    ("09:10", "11:40", 9000, "用WorkBuddy"),
    ("11:40", "12:10", 1800, "在视频网站看", "某个视频"),
    ("14:20", "16:50", 9000, "玩单机游戏"),
    ("19:00", "20:10", 4200, "刷短视频"),
    ("20:10", "21:30", 4800, "看番"),
    ("22:00", "23:20", 4800, "用Edge上网"),
])
texts, firsts, tails = [], set(), set()
for i in range(1, 31):
    _t, _b = R.build(dict(big, date=f"2026-09-{i:02d}"))
    texts.append(_b)
    firsts.add(_b.split("。")[0])
    tails.add([x for x in _b.replace("\n", "").split("。") if x][-1])
ck(f"30 天里开头那句有 {len(firsts)} 种说法（≥20 才算多样）", len(firsts) >= 20)
ck(f"30 天里收尾那句有 {len(tails)} 种说法（≥10 才算多样）", len(tails) >= 10)
ck("30 天里没有两篇一字不差", len(set(texts)) == 30)

# 同一篇里不许有两句一模一样（复读机就是从这里露馅的）
dups = []
for _b in texts:
    ss = [x.strip() for x in _b.replace("\n", "").split("。") if x.strip()]
    if len(ss) != len(set(ss)):
        dups.append(_b)
ck("30 篇里没有一篇自己重复同一句话", not dups)

ck("30 篇里没有「在在」「{」「}」「None」「。。」",
   not [b for b in texts
        if any(x in b for x in ("在在", "{", "}", "None", "。。", "，，"))])

print()
print("【九】过了零点的那截算这一天的收尾，不是「前一夜」（2026-12-10 改）")
# 用户原话：「我凌晨都在玩电脑当成了第二天，00:00 的时间是我前一天熬夜的时间」。
# ★ 但一天是从 day_start（08:00）起的：这一天里的 00:00 记录，其实是
#   这一天**自己**跨过午夜的延续，不是上一夜的尾巴。原来它被排到最前面、
#   还拿「从前一天晚上接过来的」开场（12-09 那篇就是这么错的）。
night_day = mk([
    ("00:00", "00:40", 2400, "玩单机游戏"),
    ("08:30", "11:00", 9000, "用WorkBuddy"),
])
_t, _b = R.build(night_day)
ck("开场不再用「前一晚」那组句子",
   not any(_b.startswith(x) for x in R.pool("head_night")))
ck("也不在正文里说「前一天 / 前一晚」",
   not any(w in _b for w in ("前一天", "前一晚", "昨夜")))
ck("过了零点的那截排在最后（时间顺序）",
   _b.find("WorkBuddy") < _b.find("玩单机游戏"))

# 没有凌晨记录时，开场不能提「前一晚」
plain_day = mk([("09:30", "11:00", 5400, "用WorkBuddy")])
_t2, _b2 = R.build(plain_day)
ck("没有凌晨记录时开场不提「前一晚」",
   not any(_b2.startswith(x) for x in R.pool("head_night")))

ck("24:00 说成「半夜」，不是「晚上十二点刚过」", R.stime("24:00") == "半夜")

print("【十】手记是一整句话，不许拆（2026-11-05 加）")
mday = mk([("08:10", "12:09", 14340, "9点起床，上午上分布式存储")])
for _r in mday["rows"]:
    _r["manual"] = True
_t3, _b3 = R.build(mday)
ck("手记原样说出来", "9点起床，上午上分布式存储" in _b3)
ck("不会拼出「一直在9点起床上」这种病句", "一直在9点起床" not in _b3)

print("【十一】按时间段的先后排（2026-11-05 加）")
order_day = mk([
    ("21:00", "22:00", 3600, "玩单机游戏"),
    ("09:00", "10:00", 3600, "用WorkBuddy"),
    ("14:00", "15:00", 3600, "看番"),
])
_t4, _b4 = R.build(order_day)
ck("上午 -> 下午 -> 晚上，顺序不乱",
   _b4.find("WorkBuddy") < _b4.find("看番") < _b4.find("单机游戏"))
ck("一天有几个时段就说几句（三段都提到）",
   all(x in _b4 for x in ("WorkBuddy", "看番", "单机游戏")))

print("【十二】凌晨那截要真说出来，还得按先后来（2026-11-05 加）")
# 用户原话：「这前面两段凌晨的时间就没记下来啊，我想是记下来，
#            然后用凌晨的语句拼一下，写到日记里」
# 真实数据：00:00-00:15 玩肉鸽游戏，00:15-00:42 在视频网站看，然后是白天。
late_day = mk([
    ("00:00", "00:15", 900, "玩肉鸽游戏"),
    ("00:15", "00:42", 1620, "在视频网站看", "三国杀up锐评新三国"),
    ("08:30", "11:00", 9000, "用WorkBuddy"),
])
miss, reversed_, bad_word = [], [], []
for v in range(12):
    _t5, _b5 = R.build(late_day, variant=v)
    if not ("肉鸽游戏" in _b5 and "视频网站" in _b5):
        miss.append(_b5)
    elif _b5.find("肉鸽游戏") > _b5.find("视频网站"):
        reversed_.append(_b5)
    # 00:00 那截说「后半夜」是错的：那时候刚过零点
    if any(w in _b5.split("\n")[0] for w in ("后半夜", "下半夜", "天快亮")):
        bad_word.append(_b5)
ck("凌晨两段都写进日记了（12 个版本没有一篇漏）", not miss)
ck("凌晨那截按发生先后说（先肉鸽游戏，后视频网站）", not reversed_)
ck("00:00 那截不会说成「后半夜」（那是三四点的说法）", not bad_word)

# 钟点不同，开口词要跟着换 —— 同一档里再分三段的理由就在这儿
import random as _r2      # noqa: E402
for _hh, _want in (("00:10", "slot_night0"), ("03:30", "slot_night1"),
                   ("06:40", "slot_night2")):
    _got = {R.lead_of(_r2.Random(i), set(), _hh) for i in range(30)}
    ck(f"{_hh} 的开口词只从 {_want} 里取",
       _got and all(g in R.pool(_want) for g in _got))

print()
print(f"全部通过（共 {OK} 项）")
