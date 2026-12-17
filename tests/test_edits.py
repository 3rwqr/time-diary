"""用户改过的记录（删除 / 改时间）—— 存、算、生效。

跑法：python tests/test_edits.py

测的是三件事：
  ① ui/edits.py 把用户可能打的写法收成 HH:MM，并且挡掉说不通的时间；
  ② 存进去、读出来是**逐项合并**（先改时间再删除，时间那条不会被冲掉）；
  ③ ui/server.py 的 _account 真的让合计跟着表格走
     （删掉一行它那段时间不算了；改过时间的行按新时长记账）。
"""

import os
import sys
import json
import shutil
import tempfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.edits as edits          # noqa: E402
import ui.server as server        # noqa: E402

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}\n      得到 {got!r}\n      应为 {want!r}")


def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {extra}")


print("\n【一】时间串：真人随手打的写法都要认")
for raw, want in [
    ("9:5", "09:05"), ("09:05", "09:05"), ("0905", "09:05"),
    ("9：5", "09:05"), ("9.05", "09:05"), ("9", "09:00"),
    ("24:00", "24:00"), (" 8:30 ", "08:30"),
    ("25:00", ""), ("9:70", ""), ("abc", ""), ("", ""), ("24:30", ""),
]:
    check(f"{raw!r} → {want!r}", edits.norm_hhmm(raw), want)

print("\n【二】起止说得通不通")
ok("00:03 → 00:12 可以", edits.span_ok("00:03", "00:12"))
ok("00:12 → 00:03 不行（倒着）", not edits.span_ok("00:12", "00:03"))
ok("相等不行（0 分钟）", not edits.span_ok("09:00", "09:00"))
ok("23:50 → 24:00 可以", edits.span_ok("23:50", "24:00"))
ok("23:50 → 00:10 不行（跨天）", not edits.span_ok("23:50", "00:10"))

print("\n【三】存盘：逐项合并、原子写、空了自己消失")
tmp = tempfile.mkdtemp(prefix="edits-")
try:
    edits.save(tmp, "2026-11-01", "k1", {"s": "00:03", "e": "00:12"})
    got = edits.load(tmp, "2026-11-01")
    check("先存时间", got, {"k1": {"s": "00:03", "e": "00:12"}})

    edits.save(tmp, "2026-11-01", "k1", {"del": True})
    got = edits.load(tmp, "2026-11-01")
    check("再删掉，时间那条还在（撤销删除后能恢复）",
          got, {"k1": {"s": "00:03", "e": "00:12", "del": 1}})

    edits.save(tmp, "2026-11-01", "k1", {"del": False})
    got = edits.load(tmp, "2026-11-01")
    check("撤销删除", got, {"k1": {"s": "00:03", "e": "00:12"}})

    edits.save(tmp, "2026-11-01", "k1", {"s": "00:03", "e": "00:02"})   # 倒着的，不该写进去
    check("倒着的起止不落盘", edits.load(tmp, "2026-11-01")["k1"]["s"], "00:03")

    # 一天里一条改动都不剩时，文件要自己消失，别在目录里留一堆 {}
    edits.save(tmp, "2026-11-03", "k2", {"del": True})
    check("存了一条删除", os.path.exists(os.path.join(tmp, "edits", "2026-11-03.json")), True)
    edits.save(tmp, "2026-11-03", "k2", {"del": False})
    check("撤销之后全空了，连文件都不留",
          os.path.exists(os.path.join(tmp, "edits", "2026-11-03.json")), False)

    # 手改坏了的文件：当没改过，不许把整页搞崩
    os.makedirs(os.path.join(tmp, "edits"), exist_ok=True)
    with open(os.path.join(tmp, "edits", "2026-11-02.json"), "w", encoding="utf-8") as f:
        f.write("{ 这不是 json")
    check("坏文件当没有", edits.load(tmp, "2026-11-02"), {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【四】_account：删掉的行不算时间，改过的行按新时长算")

D = datetime(2026, 11, 1)


def dt(h, m):
    return datetime(2026, 11, 1, h, m)


def row(key, start, end, sec, sids, app="用Edge上网"):
    return {"key": key, "start": start, "end": end, "sec": sec, "sids": sids, "app": app}


# 三条记录：00:03–00:04（1 分）、00:10–00:25（15 分）、11:25–11:39（14 分）
rows = [
    row("a", "00:03", "00:04", 60, ["s1"]),
    row("b", "00:10", "00:25", 900, ["s2", "s3"]),
    row("c", "11:25", "11:39", 840, ["s4"]),
]
span_of = {"s1": (dt(0, 3), dt(0, 4)),
           "s2": (dt(0, 10), dt(0, 18)),
           "s3": (dt(0, 18), dt(0, 25)),
           "s4": (dt(11, 25), dt(11, 39))}
app_of = {k: "用Edge上网" for k in span_of}

kept, total, groups = server._account([dict(r) for r in rows], {}, "2026-11-01",
                                      span_of, app_of)
check("没有任何改动：三行都在", len(kept), 3)
check("没有任何改动：合计 = 1+15+14 分钟", total, 60 + 900 + 840)
check("没有任何改动：分布一个程序", groups,
      [{"app": "用Edge上网", "sec": 1800, "manual": False}])

# 删掉第一条
kept, total, groups = server._account([dict(r) for r in rows], {"a": {"del": 1}},
                                      "2026-11-01", span_of, app_of)
check("删掉一行：剩两行", [r["key"] for r in kept], ["b", "c"])
check("删掉一行：那 1 分钟不算了", total, 1740)
check("删掉一行：分布也跟着少", groups,
      [{"app": "用Edge上网", "sec": 1740, "manual": False}])

# 把 00:03–00:04（1 分）改成 00:03–00:09（6 分）
kept, total, groups = server._account([dict(r) for r in rows],
                                      {"a": {"s": "00:03", "e": "00:09"}},
                                      "2026-11-01", span_of, app_of)
check("改时间：这一行显示 6 分钟",
      (kept[0]["start"], kept[0]["end"], kept[0]["sec"]), ("00:03", "00:09", 360))
check("改时间：合计按 6 分钟算", total, 360 + 900 + 840)

# 改成 00:03–00:13 会**压到**下一条（00:10–00:25）上。合计用并集，
# 压住的那 3 分钟只算一次 —— 这是 merge_span 的老规矩（同一天不会算出 25 小时）
kept, total, _g = server._account([dict(r) for r in rows],
                                  {"a": {"s": "00:03", "e": "00:13"}},
                                  "2026-11-01", span_of, app_of)
check("改时间：压到下一条时重叠只算一次",
      total, (13 - 3) * 60 + (25 - 13) * 60 + 840)

# 把 00:03 那条整体挪到 23:30 —— 顺序要跟着重排，不然它还在最前面
kept, _t, _g = server._account([dict(r) for r in rows],
                               {"a": {"s": "23:30", "e": "23:40"}},
                               "2026-11-01", span_of, app_of)
check("改时间：挪到 23:30 之后排在最后",
      [r["key"] for r in kept], ["b", "c", "a"])

# 时段行删掉要盖住它全部的原始记录（b 盖着 s2、s3 两条）
kept, total, _g = server._account([dict(r) for r in rows], {"b": {"del": 1}},
                                  "2026-11-01", span_of, app_of)
check("时段行删掉：它盖住的两条原始记录一起不算", total, 60 + 840)

# 文件里存了个倒着的起止（手改坏了）：当没改，别让整页崩
kept, total, _g = server._account([dict(r) for r in rows],
                                  {"a": {"s": "00:40", "e": "00:10"}},
                                  "2026-11-01", span_of, app_of)
check("坏了的时间当没改：原样保留",
      (kept[0]["start"], kept[0]["sec"]), ("00:03", 60))

print("\n【五】补一条：账本里没有它，也要能存、能排、能算、能删")

tmp2 = tempfile.mkdtemp(prefix="edits-add-")
try:
    check("正文先把空白压平", edits.clean_text("  下楼\n吃饭   顺便买点东西  "), "下楼 吃饭 顺便买点东西")
    check("正文超长截断（和 notes 一样 200）", len(edits.clean_text("字" * 250)), 200)

    r = edits.add(tmp2, "2026-11-01", "m1", "12:00", "13:00", "下楼吃饭")
    check("补一条：写进去了", r, {"add": 1, "s": "12:00", "e": "13:00", "text": "下楼吃饭"})
    check("补一条：读回来还是它", edits.load(tmp2, "2026-11-01")["m1"]["text"], "下楼吃饭")

    check("补一条：倒着的起止不写", edits.add(tmp2, "2026-11-01", "m2", "13:00", "12:00", "x"), {})
    check("补一条：没写内容也不写", edits.add(tmp2, "2026-11-01", "m3", "13:00", "14:00", "   "), {})
    check("补一条：上面两条都没落盘", sorted(edits.load(tmp2, "2026-11-01")), ["m1"])

    # 改它的时间：走的是同一个 save，add 和 text 都还在
    edits.save(tmp2, "2026-11-01", "m1", {"s": "12:10", "e": "13:10"})
    got = edits.load(tmp2, "2026-11-01")["m1"]
    check("补一条改时间：备注和正文都还在",
          (got.get("add"), got.get("text"), got.get("s"), got.get("e")),
          (1, "下楼吃饭", "12:10", "13:10"))

    # ★ 删不是"藏起来"：它没有原始记录可以藏，留着 del 标记只会占着位置看不见
    edits.save(tmp2, "2026-11-01", "m1", {"del": True})
    check("补一条删掉：整条真没了", edits.load(tmp2, "2026-11-01"), {})
    check("补一条删掉：空表了，文件也不留",
          os.path.exists(os.path.join(tmp2, "edits", "2026-11-01.json")), False)

    # 撤销 = 前端把内容重新发一遍（同一个键）
    edits.add(tmp2, "2026-11-01", "m1", "12:00", "13:00", "下楼吃饭")
    check("补一条撤销：又回来了", edits.load(tmp2, "2026-11-01")["m1"]["text"], "下楼吃饭")
finally:
    shutil.rmtree(tmp2, ignore_errors=True)

# _account：补的那条要按开始时间排到自己该在的位置，并且算进合计
kept, total, groups = server._account([dict(r) for r in rows],
                                      {"m9": {"add": 1, "s": "09:00", "e": "10:00",
                                              "text": "下楼吃饭"}},
                                      "2026-11-01", span_of, app_of)
check("补一条：插在 00:25 之后、11:25 之前（按开始时间）",
      [(r["key"], r["start"]) for r in kept],
      [("a", "00:03"), ("b", "00:10"), ("m9", "09:00"), ("c", "11:25")])
check("补一条：时长 = 结束 − 开始", kept[2]["sec"], 3600)
check("补一条：合计把它加上", total, 60 + 900 + 840 + 3600)
check("补一条：分布里记在它自己那句话头上（按时长多的在前）",
      groups, [{"app": "下楼吃饭", "sec": 3600, "manual": True},
               {"app": "用Edge上网", "sec": 1800, "manual": False}])
check("补一条：标了 manual（前端据此走 edits 而不是 notes）", kept[2].get("manual"), True)
check("补一条：正文就是内容区那一句", (kept[2]["app"], kept[2]["detail"]), ("下楼吃饭", ""))

# 排在最后一条之后（23:00）也照样插到底
kept, _t, _g = server._account([dict(r) for r in rows],
                               {"m8": {"add": 1, "s": "23:00", "e": "23:20", "text": "睡前"}},
                               "2026-11-01", span_of, app_of)
check("补一条：23:00 排在最后", [r["key"] for r in kept], ["a", "b", "c", "m8"])

# 补的这条压在一段已有记录上：并集只算一次（不能因为多记一条就把一天算成 26 小时）
kept, total, _g = server._account([dict(r) for r in rows],
                                  {"m7": {"add": 1, "s": "00:10", "e": "00:20", "text": "重叠"}},
                                  "2026-11-01", span_of, app_of)
check("补一条：压在已有记录上，重叠只算一次", total, 60 + 900 + 840)

# 文件被手改坏了（时间倒着）：当没这条，别让整页崩
kept, total, _g = server._account([dict(r) for r in rows],
                                  {"m6": {"add": 1, "s": "10:00", "e": "09:00", "text": "坏的"}},
                                  "2026-11-01", span_of, app_of)
check("补一条：坏时间当没有", len(kept), 3)

print("\n【六】拖动合并：两行变一行，最早开始 + 最晚结束 + 正文接起来")

# 两条不同内容的记录，合并之后应该剩一条，正文是两句接起来
m_rows = [row("a", "00:03", "00:04", 60, ["s1"], app="用Edge上网"),
          row("b", "00:10", "00:25", 900, ["s2", "s3"], app="在视频网站看视频"),
          row("c", "11:25", "11:39", 840, ["s4"], app="玩肉鸽游戏")]
kept, total, groups = server._account([dict(r) for r in m_rows],
                                      {"a": {"join": "b"}},
                                      "2026-11-01", span_of, app_of)
check("合并：两行变一行", len(kept), 2)
check("合并：留下的是被落到的那条（key = b）", [r["key"] for r in kept], ["b", "c"])
check("合并：开始用最早的、结束用最晚的",
      (kept[0]["start"], kept[0]["end"]), ("00:03", "00:25"))
check("合并：时长按跨度算（00:03–00:25 = 22 分），不是 1+15 分",
      kept[0]["sec"], 22 * 60)
check("合并：正文两句按时间顺序接起来",
      kept[0]["app"], "用Edge上网；在视频网站看视频")
check("合并：合计跟着变成 22 分 + 14 分", total, 22 * 60 + 840)
# 并出来的那一段记在"落点那条"的程序头上，名字是程序名（不是那句正文）；
# c 那行没被合过，仍按 app_of 里的程序名算（夹具里统一写成"用Edge上网"）
check("合并：并出的那 22 分钟记在落点的程序头上",
      groups[0], {"app": "在视频网站看视频", "sec": 22 * 60, "manual": False})
check("合并：合计仍是两段之和", sum(g["sec"] for g in groups), 2160)
check("合并：带上了条目数，前端能看出这一条是并出来的", kept[0].get("merged"), 2)

# 倒过来合（从下往上拖）：结果一样 —— 时间只看谁早谁晚，不看谁拖到谁身上
kept_rev, total_rev, _g = server._account([dict(r) for r in m_rows],
                                          {"c": {"join": "a"}},
                                          "2026-11-01", span_of, app_of)
check("反方向合并：留下的换成 a", [r["key"] for r in kept_rev], ["a", "b"])
check("反方向合并：起止一样（23:25 之前先 00:03）",
      (kept_rev[0]["start"], kept_rev[0]["end"]), ("00:03", "11:39"))

# 链式：先把 a 并到 b，再把这个结果并到 c —— 三条应该收成一条
chain = [dict(r) for r in m_rows]
chain[1]["sids"] = ["s2", "s3"]
kept3, total3, _g = server._account(chain,
                                    {"a": {"join": "b"}, "b": {"join": "c"}},
                                    "2026-11-01", span_of, app_of)
check("链式合并：三条收成一条", [r["key"] for r in kept3], ["c"])
check("链式合并：起止跨住全部", (kept3[0]["start"], kept3[0]["end"]), ("00:03", "11:39"))
check("链式合并：正文三句都在", kept3[0]["app"].count("；"), 2)

# 合并结果再改时间：以改的为准，不能让被并进来的那条把它拽回去
kept_e, total_e, _g = server._account([dict(r) for r in m_rows],
                                      {"a": {"join": "b"}, "b": {"s": "05:00", "e": "06:00"}},
                                      "2026-11-01", span_of, app_of)
check("合并后改时间：以看得见那一条为准",
      (kept_e[0]["start"], kept_e[0]["end"], kept_e[0]["sec"]),
      ("05:00", "06:00", 3600))

# 撤销合并：去掉那句话，两条原样回来
kept_u, total_u, _g = server._account([dict(r) for r in m_rows],
                                      {"a": {"join": ""}},
                                      "2026-11-01", span_of, app_of)
check("撤销合并：两条都回来", len(kept_u), 3)
check("撤销合并：合计回到原来的 1+15+14 分", total_u, 60 + 900 + 840)

# 组里有一条被删过 → 整组都不要（正常操作碰不到，防手改文件）
kept_d, total_d, _g = server._account([dict(r) for r in m_rows],
                                      {"a": {"join": "b"}, "b": {"del": 1}},
                                      "2026-11-01", span_of, app_of)
check("组里有条被删：整组不出现", [r["key"] for r in kept_d], ["c"])
check("组里有条被删：那 16 分钟整段不算", total_d, 840)

# 进行中的那条并进来：合并后还是「进行中」，不硬给它编一个结束时间
o_rows = [row("a", "00:03", "00:04", 60, ["s1"], app="用Edge上网"),
          row("z", "20:10", None, 600, ["s9"], app="玩肉鸽游戏")]
o_rows[1]["ongoing"] = True
span2 = dict(span_of)
span2["s9"] = (dt(20, 10), dt(20, 30))
kept_o, _t, _g = server._account(o_rows, {"a": {"join": "z"}},
                                 "2026-11-01", span2, app_of)
check("合并进行中的那条：还是进行中（不编结束时间）",
      (kept_o[0]["ongoing"], kept_o[0]["end"]), (True, None))
check("合并进行中的那条：开始取最早那条的", kept_o[0]["start"], "00:03")

# 手记也能被合进来：正文里要有他写的那句话
kept_m, total_m, _g = server._account([dict(r) for r in m_rows],
                                      {"m1": {"add": 1, "s": "12:00", "e": "13:00",
                                              "text": "下楼吃饭"},
                                       "m1": {"add": 1, "s": "12:00", "e": "13:00",
                                              "text": "下楼吃饭", "join": "b"}},
                                      "2026-11-01", span_of, app_of)
mm = next(r for r in kept_m if r["key"] == "b")
check("手记并进一条记录：正文里有两句",
      "下楼吃饭" in mm["app"] and "在视频网站看视频" in mm["app"], True)
check("手记并进去之后：它自己不再单独占一行", len(kept_m), 3)

# 两句接起来的三条规矩（前端 joinTwo 必须一模一样）
check("合并正文：一句包含另一句时只留长的",
      server._join_two("玩肉鸽游戏，顺带在视频网站看三国杀", "在视频网站看三国杀"),
      "玩肉鸽游戏，顺带在视频网站看三国杀")
check("合并正文：反过来的包含也认得",
      server._join_two("在视频网站看三国杀", "玩肉鸽游戏，顺带在视频网站看三国杀"),
      "玩肉鸽游戏，顺带在视频网站看三国杀")
check("合并正文：两句一样不写两遍",
      server._join_two("玩肉鸽游戏", "玩肉鸽游戏"), "玩肉鸽游戏")
check("合并正文：没关系就接起来",
      server._join_two("玩肉鸽游戏", "在视频网站看视频"), "玩肉鸽游戏；在视频网站看视频")

# 2026-11-04：整句不相等、里面某半句复读 —— 老版本只比整句，一条都拦不住。
# 这 6 句是他 11-03 20:08–21:45 那一段真实合并出来的（merged=6）。
print("\n【七】合并正文：重复的小句只留一次")
_SIX = [
    "边看视频边用WorkBuddy",
    "用WorkBuddy，顺带在Edge上看时间日记",
    "在视频网站看桌面端直播间，顺手开着WorkBuddy",
    "在视频网站看互联网架构就这？1个故事讲清楚，顺手开着WorkBuddy",
    "用WorkBuddy",
    "在Edge上看时间日记，顺手开着WorkBuddy",
]
_t = ""
for _s in _SIX:
    _t = server._join_two(_t, _s)
check("6 条并成一条：复读的「顺手开着WorkBuddy」只剩一次", _t.count("顺手开着WorkBuddy"), 1)
check("6 条并成一条：复读的「用WorkBuddy」不再单独出现", _t.count("；用WorkBuddy"), 0)
check("6 条并成一条：重复的「在Edge上看时间日记」只剩一次", _t.count("在Edge上看时间日记"), 1)
check("6 条并成一条：两个视频标题都还在（信息一条都没丢）",
      ("桌面端直播间" in _t) and ("互联网架构就这" in _t), True)
check("6 条并成一条：结果比硬接短了一大截", len(_t) < len("；".join(_SIX)) - 30, True)

check("小句被前面某句包含：不要它",
      server._join_two("边看视频边用WorkBuddy", "用WorkBuddy"), "边看视频边用WorkBuddy")
check("反过来：后面那句更全，顶掉前面那句",
      server._join_two("用WorkBuddy", "边看视频边用WorkBuddy"), "边看视频边用WorkBuddy")
check("前半句不同、尾巴相同：尾巴只留一次，且逗号原样保留",
      server._join_two("在视频网站看视频甲，顺手开着WorkBuddy", "在视频网站看视频乙，顺手开着WorkBuddy"),
      "在视频网站看视频甲，顺手开着WorkBuddy；在视频网站看视频乙")
check("单字小句被更长的同义句吸收，不并排留两个",
      server._join_two("玩，看视频", "玩单机游戏"), "玩单机游戏，看视频")
check("半角标点也认，而且拼回去还是半角",
      server._join_two("看视频,顺手开着WorkBuddy", "看视频,顺手开着WorkBuddy"), "看视频,顺手开着WorkBuddy")

# 性质检查：结果里任意两小句，互相都不该再是包含关系
_segs = [p for _sp, p in server._segs(_t)]
_dup = [a for i, a in enumerate(_segs) for b in _segs[i + 1:] if a in b or b in a]
check("6 条并成一条：结果里再没有互相包含的两小句", _dup, [])

print(f"\n=== {PASS} 项通过，{FAIL} 项失败 ===")
sys.exit(1 if FAIL else 0)
