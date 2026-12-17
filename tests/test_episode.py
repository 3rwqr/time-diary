"""验证「时段聚合」：把一堆几分钟的小行，收成一句「边A边B」。

必须成立的性质：
  1. 各段秒数总和守恒（聚合只是换个摆法，不增不减）
  2. 够长的行（≥ focus_sec）绝不被并进去 —— 它是重点，也是分界线
  3. 只有一个程序的时段不合并（同程序的活儿上一级已经干完了）
  4. 一个时段跨度不超过 max_span_sec
  5. focus_sec = 0 时原样返回
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import server            # noqa: E402
import store.store as ui_store   # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = "2026-10-31"


def sess(exe, app, title, a, b):
    t0 = datetime.fromisoformat(f"{DAY}T{a}")
    t1 = datetime.fromisoformat(f"{DAY}T{b}") if b else None
    return {"exe": exe, "app": app, "title": title,
            "start": t0.isoformat(), "end": t1.isoformat() if t1 else None}


def build(sessions, focus=900, gap=300):
    """/api/day 的完整链路：建行 → 同程序拼接 → 时段聚合 → 相邻同名时段合并"""
    rows, spans = [], []
    for s in sessions:
        end = s.get("end")
        b = server.span_bounds(s.get("start"), end)
        rows.append({
            "start": s["start"][11:16],
            "end": end[11:16] if end else None,
            "app": s.get("app", ""),
            "exe": os.path.basename(s.get("exe", "")),
            "title": s.get("title", ""),
            "details": server.pick_details(
                s.get("app", ""), [s["title"]] if s.get("title") else []),
            "ongoing": end is None,
            "sec": server.span_sec(s.get("start"), end),
            "_b": b,
        })
        if b:
            spans.append(b)
    raw_total = sum(r["sec"] for r in rows)
    rows = server.merge_fragments(rows, gap)
    rows = server.group_episodes(rows, gap, focus, focus * 2)
    rows = server.merge_same_episodes(rows, focus * 2)
    return rows, raw_total


def show(title, rows):
    print(f"\n--- {title} ---")
    for r in rows:
        flag = " ★" if r.get("episode") else ""
        print(f"  {r['start']} – {r['end'] or '现在':5}  {r['app']:<26}"
              f"{server.span_sec('2000-01-01T' + r['start'], '2000-01-01T' + r['end']) if r['end'] and r['end'] > r['start'] else r['sec']:>6}塞"
              f" 实测 {r['sec']:>5}秒{flag}")


def case_messy_afternoon():
    """用户截图里那种：一堆 5~9 分钟的碎片"""
    s = [
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:10:27", "14:18:32"),
        sess("dy.exe", "刷短视频", "短视频", "14:18:32", "14:23:32"),
        # 空了 8 分钟（超过 gap=5 分钟）→ 时段在这一级第一次断开
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:31:20", "14:38:40"),
        sess("dy.exe", "刷短视频", "短视频", "14:38:40", "14:44:10"),
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:44:10", "14:47:30"),
        sess("dy.exe", "刷短视频", "短视频", "14:47:30", "14:52:25"),
    ]
    rows, raw = build(s)
    show("构造：一堆 5~9 分钟的碎片（focus=15 分钟）", rows)

    # 时段聚合会先断成两条（间隔 8 分钟 > gap），可两条的名字一模一样，
    # 第三级再并回一条 —— 用户截图里的「上下两个相同的」正是这个。
    assert len(rows) == 1, f"上下同名，应并成 1 条，实际 {len(rows)}"
    assert rows[0].get("episode")
    assert rows[0]["app"] == "边用WorkBuddy边刷短视频", rows[0]["app"]
    assert rows[0]["start"] == "14:10" and rows[0]["end"] == "14:52", "起止取最早到最晚"
    assert sum(r["sec"] for r in rows) == raw, f"时长不守恒 {sum(r['sec'] for r in rows)} != {raw}"
    print(f"  ✓ 时段先按 8 分钟空隙断成两条，同名再并回一条 14:10–14:52")
    print(f"  ✓ 总秒数守恒 {raw} 秒")


def case_long_stays_alone():
    """够长的行是重点，不许被并进时段"""
    s = [
        sess("bili.exe", "看视频", "视频", "12:42:36", "13:13:33"),   # 31 分钟
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "13:20:00", "13:25:00"),
        sess("dy.exe", "刷短视频", "短视频", "13:25:00", "13:30:00"),
    ]
    rows, raw = build(s)
    show("构造：一条 31 分钟 + 两条小碎片", rows)
    assert rows[0]["app"] == "看视频" and not rows[0].get("episode"), "长行不该被并"
    assert rows[0]["sec"] == 1857
    assert rows[1].get("episode"), "后面两条该聚成时段"
    assert sum(r["sec"] for r in rows) == raw
    print("  ✓ 31 分钟那条独立成行（重点），后面两条聚成一条")


def case_wall_any_position():
    """★ 2026-11-07：够长的行**不管排第几**都要独立。

    用户问「现在小于 180 秒和后面合并、大于 900 秒单独成行，那 180 到
    900 之间呢」时顺着查出来的：原来只判断「新来的这一条」够不够长，
    所以长行排在第一位时（组里还空着）那句话根本没被执行，后面紧跟的
    短行照样能钻进来。实测 20 分钟专注 + 后面 4 分钟切走 =
    一条「边用WorkBuddy边看视频」，那 20 分钟被淹掉了。

    三种位置一次测全，因为漏掉哪一种都可能悄悄改回去。
    """
    # ① 长行在前（原来会翻车的那种）
    s = [
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:00:00", "14:20:00"),
        sess("bili.exe", "看视频", "视频", "14:21:00", "14:25:00"),
    ]
    rows, raw = build(s)
    show("构造①：20 分钟在前，4 分钟紧跟（缝 60 秒）", rows)
    assert len(rows) == 2, f"应该两行，实际 {len(rows)} 行"
    assert rows[0]["app"] == "用WorkBuddy" and not rows[0].get("episode"), \
        "长行排第一也必须独立，不能被后面的碎片卷进时段"
    assert rows[0]["sec"] == 1200 and sum(r["sec"] for r in rows) == raw

    # ② 长行在中间
    s = [
        sess("bili.exe", "看视频", "视频", "14:00:00", "14:04:00"),
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:05:00", "14:25:00"),
        sess("db.exe", "豆包", "豆包", "14:26:00", "14:30:00"),
    ]
    rows, raw = build(s)
    show("构造②：4 分钟 + 20 分钟 + 4 分钟", rows)
    assert [r["app"] for r in rows] == ["看视频", "用WorkBuddy", "豆包"], \
        [r["app"] for r in rows]
    assert all(not r.get("episode") for r in rows), "三条都该独立站着"
    assert sum(r["sec"] for r in rows) == raw

    # ③ 长行在最后（本来就没问题，留着防回退）
    s = [
        sess("bili.exe", "看视频", "视频", "14:00:00", "14:04:00"),
        sess("wb.exe", "用WorkBuddy", "WorkBuddy", "14:05:00", "14:25:00"),
    ]
    rows, raw = build(s)
    show("构造③：4 分钟 + 20 分钟在后", rows)
    assert len(rows) == 2 and rows[1]["app"] == "用WorkBuddy"
    assert sum(r["sec"] for r in rows) == raw
    print("  ✓ 长行在前 / 中 / 后三种位置都独立，时长一分不差")


def case_span_cap():
    """时段跨度超过 max_span_sec 就断开，不许一天糊成一条"""
    s = []
    t = datetime.fromisoformat(f"{DAY}T09:00:00")
    for i in range(10):                      # 10 个 3 分钟，首尾相接 = 30 分钟
        a, b = t, t + timedelta(minutes=3)
        s.append(sess("a.exe" if i % 2 else "b.exe", "甲" if i % 2 else "乙", "",
                      a.strftime("%H:%M:%S"), b.strftime("%H:%M:%S")))
        t = b
    rows, raw = build(s, focus=900)
    spans = [(r["start"], r["end"]) for r in rows]
    print(f"\n--- 构造：10 个 3 分钟首尾相接（共 30 分钟，上限也是 30）---\n  {spans}")
    assert all(r.get("episode") for r in rows)
    assert sum(r["sec"] for r in rows) == raw
    print(f"  ✓ 收成 {len(rows)} 条，没有超过 30 分钟的那条")

    # 放到 42 分钟：两条重叠的长行加起来**超过**上限 → 不硬拼，各站一行
    #   （2026-11-08 起，重叠也要受跨度上限管；原来是无条件并成一条，
    #    于是"玩 3 小时中间切了几下"会变成一条 3 小时的怪物行）
    s2 = []
    t = datetime.fromisoformat(f"{DAY}T09:00:00")
    for i in range(14):
        a, b = t, t + timedelta(minutes=3)
        s2.append(sess("a.exe" if i % 2 else "b.exe", "甲" if i % 2 else "乙", "",
                       a.strftime("%H:%M:%S"), b.strftime("%H:%M:%S")))
        t = b
    rows2, raw2 = build(s2, focus=900)
    # 甲乙交替 → 上一级把它们各自拼成跨全程的长行 → 两条重叠、加起来 42 分钟，
    # 超过 30 分钟上限 → 不拼（拼了就是一条糊住 42 分钟的大杂烩）。
    # 时长只要不超过「各段相加」就对：那是"同一段时间被算两遍"的底线。
    got = sum(r["sec"] for r in rows2)
    assert got <= raw2, f"并集不可能大于相加 {got} > {raw2}"
    assert len(rows2) == 2, f"42 分钟超了上限，该分成两条，实际 {len(rows2)}"
    print(f"  ✓ 42 分钟（甲乙交替各 7 段）收成 {len(rows2)} 条，"
          f"合计 {got} 秒 = 相加 {raw2} 秒")


def case_wall_owns_itself():
    """★ 2026-11-08：长行中间夹着别的程序，长行不许变成「边A边B」

    用户 11-07 晚上那条：21:05 玩到 00:42 一直在玩，中间在游戏和 视频网站 之间
    来回切了几次。上一级把游戏拼成一条跨全程的长行，视频网站 那几段落在它肚子里
    （时间上是重叠的）。原来的重叠规则是"无条件并成一条"，于是整晚变成
    「边玩单机游戏边看视频 3 小时 37 分」—— 那条 3.5 小时的重点被 5 分钟插曲淹掉。
    现在长行不接人，短的那几段各自站着，交给 absorb_small 归位（只加秒数、
    不改起止）。
    """
    s = [
        sess("ws.exe", "玩单机游戏", "Some Game Title", "21:05:00", "22:22:00"),
        sess("bb.exe", "看视频", "", "22:23:00", "22:26:00"),
        sess("ws.exe", "玩单机游戏", "Some Game Title", "22:26:00", "23:40:00"),
    ]
    rows, raw = build(s)
    show("构造：77 分钟玩单机游戏 + 3 分钟看视频 + 74 分钟玩单机游戏", rows)
    assert len(rows) == 2, rows
    big = rows[0]
    assert big["app"] == "玩单机游戏" and not big.get("episode"), big["app"]
    assert big["start"] == "21:05" and big["end"] == "23:40", (big["start"], big["end"])
    assert big["sec"] == raw - 180, big["sec"]
    assert rows[1]["app"] == "看视频" and rows[1]["sec"] == 180, rows[1]
    print("  ✓ 长行还是「玩单机游戏 21:05–23:40」，那 3 分钟另站一行（等 absorb 归位）")
    print("  ✓ 两行时长之和一分不多一分不少")


def case_three_or_more():
    """三个以上程序：不硬凑「边A边B边C」"""
    s = [
        sess("a.exe", "刷短视频", "", "09:00:00", "09:04:00"),
        sess("b.exe", "用WorkBuddy", "", "09:04:00", "09:09:00"),
        sess("c.exe", "看视频", "", "09:09:00", "09:12:00"),
    ]
    rows, _ = build(s)
    show("构造：三个程序各一段", rows)
    assert len(rows) == 1
    # ★ 2026-11-01 改：不再报「等 N 个」（计数不是内容）；
    #   这一组三个程序都没有标题，看不出在干嘛，才补「来回切」解释并列关系。
    assert rows[0]["app"] == "用WorkBuddy、刷短视频来回切", rows[0]["app"]
    assert [p["app"] for p in rows[0]["parts"]] == ["用WorkBuddy", "刷短视频", "看视频"]
    print("  ✓ 文案「用WorkBuddy、刷短视频来回切」，不报程序个数")
    print("  ✓ parts 带着各自的时长，悬停能看到")

    # 一旦下面已经有具体内容，名字就退回去当标签 —— 不然一整天十条全带「来回切」
    s2 = [
        sess("a.exe", "刷短视频", "某条短视频标题一二三", "09:00:00", "09:04:00"),
        sess("b.exe", "用WorkBuddy", "", "09:04:00", "09:09:00"),
        sess("c.exe", "看视频", "", "09:09:00", "09:12:00"),
    ]
    rows2, _ = build(s2)
    assert rows2[0]["app"] == "用WorkBuddy、刷短视频", rows2[0]["app"]
    assert rows2[0]["details"], "标题应该被洗成内容"
    print("  ✓ 有内容时只写「用WorkBuddy、刷短视频」，不加「来回切」")


def case_single_app():
    """一个程序的小行不聚合（同程序的活儿上一级已经干完了）"""
    s = [
        sess("a.exe", "刷短视频", "", "09:00:00", "09:03:00"),
        sess("a.exe", "刷短视频", "", "09:10:00", "09:13:00"),   # 空 7 分钟 > gap
    ]
    rows, _ = build(s)
    assert len(rows) == 2 and not any(r.get("episode") for r in rows)
    print("\n  ✓ 同一个程序断成两截，不会被硬凑成一条")


def case_focus_zero():
    s = [
        sess("a.exe", "甲", "", "09:00:00", "09:02:00"),
        sess("b.exe", "乙", "", "09:02:00", "09:04:00"),
    ]
    rows, _ = build(s, focus=0)
    assert len(rows) == 2 and not any(r.get("episode") for r in rows)
    print("  ✓ focus_sec = 0 时原样返回")


def case_same_neighbors():
    """第三级：相邻两条「做的是同一件事」就并成一条"""
    # ① 中间断 10 分钟（≤ 时段上限 30 分钟）→ 并
    s = [
        sess("wb.exe", "用WorkBuddy", "", "14:10:00", "14:18:00"),
        sess("dy.exe", "刷短视频", "", "14:18:00", "14:23:00"),
        sess("wb.exe", "用WorkBuddy", "", "14:33:00", "14:41:00"),
        sess("dy.exe", "刷短视频", "", "14:41:00", "14:52:00"),
    ]
    rows, raw = build(s)
    show("构造：同名两段，中间空 10 分钟", rows)
    assert len(rows) == 1, f"应该并成 1 条，实际 {len(rows)}"
    assert rows[0]["start"] == "14:10" and rows[0]["end"] == "14:52"
    assert sum(r["sec"] for r in rows) == raw, "两段之间的空档不许算进时长"
    print(f"  ✓ 14:10–14:52 一条，时长 {raw} 秒（中间 10 分钟不算）")

    # ② 中间断 3 小时（> 上限）→ 不并，仍是两条
    s2 = [
        sess("wb.exe", "用WorkBuddy", "", "09:00:00", "09:05:00"),
        sess("dy.exe", "刷短视频", "", "09:05:00", "09:10:00"),
        sess("wb.exe", "用WorkBuddy", "", "12:10:00", "12:15:00"),
        sess("dy.exe", "刷短视频", "", "12:15:00", "12:20:00"),
    ]
    rows2, _ = build(s2)
    show("构造：同名两段，中间空 3 小时", rows2)
    assert len(rows2) == 2, f"隔太久不该并，实际 {len(rows2)}"

    # ③ 普通行（不是时段）同名也不并：上午用微信、下午用微信
    s3 = [
        sess("wx.exe", "微信", "", "09:00:00", "09:20:00"),
        sess("wx.exe", "微信", "", "09:30:00", "09:50:00"),   # 空 10 分钟 > gap
    ]
    rows3, _ = build(s3)
    assert len(rows3) == 2 and not any(r.get("episode") for r in rows3), \
        "普通行不该被第三级并掉（否则会造出「跨 3 小时却只 20 分钟」的行）"
    print("\n  ✓ 普通行（上午/下午都用微信）保持两条，不被硬并")


def case_real(day):
    rows, spans = [], []
    for s in ui_store.read_day(os.path.join(ROOT, "data"), day):
        end = s.get("end")
        b = server.span_bounds(s.get("start"), end)
        rows.append({
            "start": s["start"][11:16], "end": end[11:16] if end else None,
            "app": s.get("app", ""), "exe": os.path.basename(s.get("exe", "")),
            "title": s.get("title", ""), "ongoing": end is None,
            "sec": server.span_sec(s.get("start"), end), "_b": b,
        })
        if b:
            spans.append(b)
    if not rows:
        print(f"  （{day} 没数据）")
        return
    raw_total = sum(r["sec"] for r in rows)
    union = server.merge_span(spans)
    m1 = server.merge_fragments(rows, 300)
    m2 = server.group_episodes(m1, 300, 900, 1800)
    m3 = server.merge_same_episodes(m2, 1800)
    show(f"真实 {day}：{len(rows)} 条原始 → 拼 {len(m1)} 行 → 时段 {len(m2)} 行"
         f" → 去重同名 {len(m3)} 行", m3)
    # ★ 2026-11-08：原始记录**自己**就互相重叠的那些天（10-29 并行记账的遗留，
    #   10-28 那十来条 0 秒的记录）不能拿并集当上界 —— 一天里两条记录已经各自
    #   声称同一段时间，任何"一行都不丢"的摆法都必然超过并集。那种日子只查
    #   "有没有漏时间"，不查"有没有多算"。新数据不可能这样（前台同一时刻只有一个）。
    legacy = raw_total > union * 1.10
    got = sum(r["sec"] for r in m3)
    if legacy:
        assert got >= union, "就算原始记录互相重叠，各行之和也不许比并集小（那是漏时间）"
        print(f"  （这天的原始记录自己就重叠：相加 {raw_total} 秒 > 并集 {union} 秒 ——"
              f" 10-29 并行记账的遗留，只查漏没漏）")
        return
    # ★ 2026-11-01：上界从「原始相加」改成「真实并集 × 1.10」。
    #   时段行的 sec 用的是**区间**并集（它在 DESIGN 里的定义是"这段时间
    #   就在这几个程序之间打转，整段都归它"），而 merge_fragments 拼出来的
    #   行，区间里有空档 —— 于是各行之和会比真实经过的时间多一点
    #   （10-31 是 40027 / 38731 ≈ +3%）。原来的「不超过原始相加」在
    #   时段化的那天必然红，因为它测的是上一级的口径。
    #   这里真正要防的是**同一段时间被算两遍**（10-29 老数据翻倍那种），
    #   所以拿真实并集当基准，留 10% 容差。
    assert got <= union * 1.10, f"各行时长和比真实经过时间多太多 {got} > {union}"
    assert union <= got, "时段不该漏时间：各行之和要覆盖真实并集"
    print(f"  ✓ 真实经过 {union / 3600:.2f} 小时；各行时长和 {got} 秒"
          f"（比并集多 {(got - union) / union * 100:+.1f}%，空档计入时段所致）")


def case_sentence():
    """时段行那句话：内容归到具体程序上，再倒装成「在X上做什么」"""
    # ① 两条时长相当，谁有内容谁当主语
    parts = [{"app": "看视频", "sec": 872}, {"app": "用Edge上网", "sec": 860}]
    got = server.episode_sentence(parts, {"用Edge上网": ["ChatGPT"]}, [])
    # ★ 侧句用哪种说法，取决于搭子的名字是「动作」还是「还挂着的平台」：
    #   「看视频网站」→ 顺手开着视频网站；「看视频」是纯动作 → 同时还看视频。
    #   这里的名字换成了中性的「看视频」，所以期望值是后者。
    assert got == ("在Edge上看ChatGPT", "同时还看视频", "，"), got
    print("  ✓ 内容归到 Edge：在Edge上看ChatGPT，同时还看视频")

    # ② 内容在边角料里（44 秒 vs 28 分钟）—— 主语必须还是主程序，
    #    否则读的人会以为那半小时在 Edge 上（10-31 15:02 实测踩到）
    parts2 = [{"app": "刷短视频", "sec": 1702}, {"app": "用Edge上网", "sec": 44}]
    got2 = server.episode_sentence(parts2, {"用Edge上网": ["时间日记"]}, [])
    assert got2 == ("刷短视频", "顺带在Edge上看时间日记", "，"), got2
    print("  ✓ 边角料不当主语：刷短视频，顺带在Edge上看时间日记")

    # ③ 内容是个指令（「生成九张神社图」）—— 说成「在看」就是病句，不拼
    parts3 = [{"app": "看视频", "sec": 492}, {"app": "用WorkBuddy", "sec": 410}]
    assert server.episode_sentence(
        parts3, {"看视频": ["参考我给你的图片，生成9张图"]}, []) is None
    print("  ✓ 指令类内容不硬拼，退回旧写法")

    # ④ 标题自带问号时不再补逗号
    #    ★ 这里必须写「看视频网站」而不是「看视频」：as_phrase 认的是
    #      「看 + 平台名」这个结构（看视频网站 → 在视频网站看），「看视频」是纯动作、
    #      拆不出平台，as_phrase 会返回空，这一行就拼不出来了。
    parts4 = [{"app": "看视频网站", "sec": 900}, {"app": "看番", "sec": 500}]
    got4 = server.episode_sentence(parts4, {"看视频网站": ["vLLM 是什么？"]}, [])
    assert got4 == ("在视频网站看vLLM 是什么？", "同时还看番", ""), got4
    print("  ✓ 标题结尾是问号就不补逗号：…是什么？同时还看番")

    # ⑤ 认不出的名字（看番 / 玩XX 没有专名可剥）不硬套
    assert server.with_content("看番", "某番") == "", "看番剥不出地名，不许拼"
    assert server.side_clause("看番") == "同时还看番"
    assert server.side_clause("豆包") == "顺手开着豆包"
    print("  ✓ 认不出就原样：看番 / 豆包")



if __name__ == "__main__":
    print("=" * 70)
    case_messy_afternoon()
    case_long_stays_alone()
    case_wall_any_position()
    case_span_cap()
    case_wall_owns_itself()
    case_three_or_more()
    case_single_app()
    case_same_neighbors()
    case_focus_zero()
    case_sentence()
    print("\n" + "=" * 70 + "\n真数据")
    for d in ("2026-10-31", "2026-10-29"):
        case_real(d)
    print("\n全部通过")
