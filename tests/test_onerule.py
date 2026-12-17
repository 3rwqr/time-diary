"""验证「最短写成一行」（2026-11-15 把三格设置并成的一格）。

它替掉了原来三级（碎片合并间隔 / 小碎片并进相邻 / 多久以上单独成行），
所以要守住的性质变成四条：

  1. 同一个程序的两段，中间只夹着**不够长**的别的程序 → 累加成一条，
     起止取第一段开始到最后一段结束，「多久」是各段相加。
  2. 中间夹着**够长**的别的程序 → 断开；断开后不够长的那一截整条不写。
  3. 累计不够门槛 → 不写（用户 2026-11-15 选的就是"真的不写"）。
  4. 用户改过时间 / 写过说明的那一行，多短都得留（否则他的改动没地方落）。
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import server  # noqa: E402

OK = 0


def ck(what, cond, extra=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {what}")
    else:
        print(f"  ✗ {what}   {extra}")
        raise SystemExit(1)


def seg(app, start, minutes, sid=None):
    """造一段：start 是 "HH:MM:SS"，minutes 是分钟数。"""
    base = datetime(2026, 11, 14)
    h, m, s = (int(x) for x in start.split(":"))
    a = base + timedelta(hours=h, minutes=m, seconds=s)
    b = a + timedelta(minutes=minutes)
    return {
        "start": a.strftime("%H:%M"), "end": b.strftime("%H:%M"),
        "app": app, "exe": app + ".exe", "title": app,
        "details": [], "ongoing": False,
        "sec": minutes * 60, "sid": sid or f"{app}-{start}",
        "sids": [sid or f"{app}-{start}"],
        "_b": (a, b),
    }


def show(title, rows):
    print(f"\n--- {title} ---")
    for r in rows:
        print(f"  {r['start']} – {r['end']}  {r['sec'] / 60:>5.0f} 分  {r['app']}")


def case_sum():
    """A 2 分 → B 1 分 → A 30 分：A 累加 32 分，B 不写"""
    rows = [
        seg("A", "14:00:00", 2),
        seg("B", "14:03:00", 1),
        seg("A", "14:06:00", 30),
    ]
    out = server.merge_by_app(rows, 900)
    show("累加", out)
    ck("只剩一条", len(out) == 1, str(len(out)))
    ck("是 A", out[0]["app"] == "A", out[0]["app"])
    ck("开始是 14:00", out[0]["start"] == "14:00", out[0]["start"])
    ck("结束是 14:36", out[0]["end"] == "14:36", out[0]["end"])
    ck("时长 32 分（相加，不是跨度）", out[0]["sec"] == 32 * 60, out[0]["sec"])


def case_wall():
    """A 2 分 → B 20 分（够长）→ A 30 分：A 断成两段，前面 2 分丢掉"""
    rows = [
        seg("A", "14:00:00", 2),
        seg("B", "14:03:00", 20),
        seg("A", "14:25:00", 30),
    ]
    out = server.merge_by_app(rows, 900)
    show("被够长的 B 打断", out)
    ck("两条", len(out) == 2, str(len(out)))
    ck("A 只留后面那段", [r["app"] for r in out] == ["B", "A"],
       str([r["app"] for r in out]))
    ck("A 是 30 分钟", out[1]["sec"] == 30 * 60, out[1]["sec"])
    ck("A 从 14:25 开始", out[1]["start"] == "14:25", out[1]["start"])


def case_drop():
    """谁都不到门槛 → 一条都不写"""
    rows = [seg("A", "14:00:00", 5), seg("B", "14:10:00", 4)]
    out = server.merge_by_app(rows, 900)
    show("全都不够", out)
    ck("空表", not out, str(out))


def case_far_gap():
    """同一个程序，中间空了两个小时 → 不是一件事，各自算"""
    rows = [seg("A", "09:00:00", 10), seg("A", "11:00:00", 10)]
    out = server.merge_by_app(rows, 900)
    show("空档太久", out)
    ck("两段都不到门槛，全不写", not out, str(out))


def case_keep():
    """用户改过的那一行，只有 3 分钟也得留"""
    rows = [seg("A", "14:00:00", 3, sid="手动那条")]
    out = server.merge_by_app(rows, 900, keep={"手动那条"})
    show("用户动过", out)
    ck("留着", len(out) == 1, str(len(out)))


def main():
    for f in (case_sum, case_wall, case_drop, case_far_gap, case_keep):
        f()
    print(f"\n=== {OK} 项通过，0 项失败 ===")


if __name__ == "__main__":
    main()
