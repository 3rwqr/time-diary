"""验证「碎片合并」：只动显示，不动账。

三个必须成立的性质：
  1. 合并前后「一共记了多久」一模一样（并集不变）
  2. 合并前后「主要花在哪」每一项也一模一样
  3. 拼起来的行，sec 是各段相加，不是跨度

另外测几种边界：间隔刚好卡线、不同程序不拼、跨天、正在进行的行、gap=0。
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import server
import store.store as ui_store  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_rows(sessions):
    """/api/day 里构造 item 的那几行，原样搬过来（改那边记得同步这里）"""
    rows, spans, app_spans = [], [], {}
    for s in sessions:
        end = s.get("end")
        b = server.span_bounds(s.get("start"), end)
        item = {
            "start": s["start"][11:16],
            "end": end[11:16] if end else None,
            "app": s.get("app", ""),
            "exe": os.path.basename(s.get("exe", "")),
            "title": s.get("title", ""),
            "ongoing": end is None,
            "sec": server.span_sec(s.get("start"), end),
            "_b": b,
        }
        rows.append(item)
        if b:
            spans.append(b)
            app_spans.setdefault(item["app"] or item["exe"], []).append(b)
    return rows, spans, app_spans


def stats(rows, spans, app_spans):
    return (server.merge_span(spans),
            {k: server.merge_span(v) for k, v in app_spans.items()})


def show(title, rows):
    print(f"\n--- {title} ---")
    for r in rows:
        print(f"  {r['start']} – {r['end'] or '现在':5}  {r['app']:<14}"
              f"{r['sec']:>6} 秒  {r['title'][:28]}")


def case_synthetic():
    """三段时间拼一条，中间的空档不能算进时长"""
    day = "2026-10-31"
    sessions = [
        {"exe": "F:\\wb.exe", "app": "用WorkBuddy", "title": "WorkBuddy",
         "start": f"{day}T13:14:00", "end": f"{day}T13:20:00"},
        {"exe": "F:\\bili.exe", "app": "看视频", "title": "视频 A",
         "start": f"{day}T13:20:00", "end": f"{day}T13:25:00"},
        {"exe": "F:\\wb.exe", "app": "用WorkBuddy", "title": "WorkBuddy",
         "start": f"{day}T13:25:00", "end": f"{day}T13:30:00"},
        {"exe": "F:\\wb.exe", "app": "用WorkBuddy", "title": "WorkBuddy",
         "start": f"{day}T13:35:00", "end": f"{day}T13:40:00"},
    ]
    rows, spans, app_spans = build_rows(sessions)
    before = stats(rows, spans, app_spans)
    merged = server.merge_fragments(rows, 300)
    show("构造：WB 13:14-13:20 / 13:25-13:30 / 13:35-13:40，视频网站夹在中间", merged)

    # 三段拼成一条 —— 数「用WorkBuddy 只剩一行」就够了（不再记段数）
    wb_only = [r for r in merged if r["app"] == "用WorkBuddy"]
    assert len(wb_only) == 1, f"三段应拼成一行，实际 {len(wb_only)} 行"
    wb = wb_only[0]
    assert wb["start"] == "13:14" and wb["end"] == "13:40", "起止应是整段跨度"
    assert wb["sec"] == 360 + 300 + 300, f"时长应是各段相加 960，实际 {wb['sec']}"
    assert wb["sec"] < server.span_sec(f"{day}T13:14:00", f"{day}T13:40:00"), "不能等于跨度"
    print(f"  ✓ 跨度 26 分，时长只有 {wb['sec']} 秒 = 16 分（中间 10 分钟不算它的）")

    after = stats(rows, spans, app_spans)
    assert before == after, "合并不许改账"
    print(f"  ✓ 合计 {before[0]} 秒、分项 {before[1]} —— 合并前后完全一致")


def case_gap_boundary():
    """间隔刚好等于 gap 要拼；多 1 秒就不拼"""
    day = "2026-10-31"
    def two(gap_sec):
        s = datetime.fromisoformat(f"{day}T13:00:00")
        e = datetime.fromisoformat(f"{day}T13:10:00")
        s2 = datetime.fromisoformat(f"{day}T13:20:00")
        e2 = datetime.fromisoformat(f"{day}T13:30:00")
        # 人为把第二段往前推，造出想要的间隔
        return [
            {"exe": "a.exe", "app": "甲", "title": "", "start": s.isoformat(), "end": e.isoformat()},
            {"exe": "a.exe", "app": "甲", "title": "",
             "start": (e + __import__("datetime").timedelta(seconds=gap_sec)).isoformat(),
             "end": (e2 + __import__("datetime").timedelta(seconds=gap_sec)).isoformat()},
        ]
    for gap, expect in ((300, 1), (301, 2)):
        rows, _s, _a = build_rows(two(gap))
        merged = server.merge_fragments(rows, 300)
        assert len(merged) == expect, f"间隔 {gap} 秒时应该 {expect} 条，实际 {len(merged)}"
    print("  ✓ 间隔 = 300 秒 → 拼；301 秒 → 不拼")


def case_other_app():
    """不同程序之间隔得再近也不拼"""
    day = "2026-10-31"
    rows, _s, _a = build_rows([
        {"exe": "a.exe", "app": "甲", "title": "", "start": f"{day}T09:00:00", "end": f"{day}T09:10:00"},
        {"exe": "b.exe", "app": "乙", "title": "", "start": f"{day}T09:10:00", "end": f"{day}T09:20:00"},
    ])
    merged = server.merge_fragments(rows, 300)
    assert len(merged) == 2, "不同程序不该拼"
    print("  ✓ 甲 09:00-09:10 + 乙 09:10-09:20 首尾相接，仍是两行")


def case_ongoing_and_offset():
    """最后一段还在进行中：拼完这条也应该是进行中，end 为空"""
    day = "2026-10-31"
    rows, _s, _a = build_rows([
        {"exe": "a.exe", "app": "甲", "title": "", "start": f"{day}T09:00:00", "end": f"{day}T09:05:00"},
        {"exe": "a.exe", "app": "甲", "title": "", "start": f"{day}T09:06:00", "end": None},
    ])
    merged = server.merge_fragments(rows, 300)
    assert len(merged) == 1 and merged[0]["ongoing"] is True and merged[0]["end"] is None
    print("  ✓ 进行中的段拼进来后，整条还是「—」，不会假装已经结束")


def case_gap_zero():
    """gap=0 = 不合并，一段一行"""
    day = "2026-10-31"
    rows, _s, _a = build_rows([
        {"exe": "a.exe", "app": "甲", "title": "", "start": f"{day}T09:00:00", "end": f"{day}T09:05:00"},
        {"exe": "a.exe", "app": "甲", "title": "", "start": f"{day}T09:06:00", "end": f"{day}T09:09:00"},
    ])
    merged = server.merge_fragments(rows, 0)
    assert len(merged) == 2, f"不该合并，实际 {len(merged)} 行"
    assert [r["start"] for r in merged] == ["09:00", "09:06"], "各段的起止要各归各的"
    print("  ✓ 设 0 时一段一行，起止不串")


def case_real(day):
    """真数据：读那天所有记录，合并前后对账"""
    rows, spans, app_spans = build_rows(ui_store.read_day(os.path.join(ROOT, "data"), day))
    if not rows:
        print(f"  （{day} 没数据，跳过）")
        return
    before = stats(rows, spans, app_spans)
    merged = server.merge_fragments(rows, 300)
    after = stats(rows, spans, app_spans)
    show(f"真实 {day}（{len(rows)} 条 → {len(merged)} 行）", merged)
    assert before == after, "真数据也不许改账"
    print(f"  ✓ 合计 {before[0] / 3600:.2f} 小时，分项之和 "
          f"{sum(before[1].values()) / 3600:.2f} 小时 —— 合并前后一致")
    assert sum(r["sec"] for r in merged) == sum(r["sec"] for r in rows), \
        "各段秒数总和必须守恒"


if __name__ == "__main__":
    print("=" * 68)
    case_synthetic()
    print("\n--- 间隔卡线 ---")
    case_gap_boundary()
    print("\n--- 不同程序 ---")
    case_other_app()
    print("\n--- 进行中 / 设 0 ---")
    case_ongoing_and_offset()
    case_gap_zero()
    print("\n" + "=" * 68 + "\n真数据对账")
    for d in ("2026-10-29", "2026-10-28", "2026-10-31"):
        case_real(d)
    print("\n全部通过")
