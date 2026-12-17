# -*- coding: utf-8 -*-
"""晚上那条「有英文要改一下」的提醒：什么时候该弹、弹什么、点通知去哪。

    python tests/test_english_remind.py

为什么要有这一支（2026-12-17）：
    用户原话：「每天如果有英文进程晚上不会主动让我打开改，
      有英文进程或者日记中有英文都应该让我改」。
    他定的三条：跟补全提醒同一个钟点（fill_time）／日记正文出现英文单词算英文／
    先弹右下角系统通知，点一下才打开界面。
    这里把四件事钉住：
      ① 日记里怎么算「有英文」（英文单词、去重、标题正文都算）
      ② 到没到点（ready）、今天有没有要提醒的（any）
      ③ 托盘：一天只弹一次；没到点 / 没有英文 / 全屏游戏 都不动；
         通知弹不出去就退回直接开界面
      ④ 通知上写的是人话；点通知知道该去开英文名卡（补全那条照旧）

★ 全程在临时目录里跑：不碰真的 data/、names/overrides.json、logs/.english-reminded。
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import ui.diary as diary      # noqa: E402
import ui.server as server    # noqa: E402
import tray                   # noqa: E402
import _fixture_names         # noqa: E402

OK = 0


def ck(name, cond, extra=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}  {extra}")
        raise SystemExit(f"挂了：{name}")


print("\n【一】日记里怎么算「有英文」")
ck("空 / 没有日记 → 空", diary.english_words(None) == [] and diary.english_words({}) == [])
ck("纯中文日记 → 空",
   diary.english_words({"text": "今天收拾了房间，晚上看了一会儿视频。"}) == [])
rec = {"title": "围着steam转的一天",
       "text": "晚上玩了 Some Game Title，又开了 steam 看商店。"}
got = diary.english_words(rec)
ck("标题 + 正文里的英文单词都算", got == ["steam", "Some", "Game", "Title"], got)
ck("大小写不同只报一次（按第一次见到的样子）", got.count("steam") == 1 and "Steam" not in got)
ck("单个字母不算", diary.english_words({"text": "看了 A 片，B 站也开了"}) == [])
ck("数字不算", diary.english_words({"text": "一共 10 小时 20 分，2026 年"}) == [])
ck("英文单词夹在中文里也认得出", diary.english_words({"text": "用Edge上网"}) == ["Edge"])


print("\n【二】english_status：到点没有、今天有没有英文要改")
tmp = tempfile.mkdtemp(prefix="td-eng-")
try:
    ndir = _fixture_names.install()          # 临时假词库（不含任何个人数据）
    data = os.path.join(tmp, "data")
    os.makedirs(os.path.join(data, "diary"))
    cfg = {"data_dir": data, "day_start": "08:00", "day_end": "00:00",
           "fill_time": "23:30"}

    one = [{"key": "unknowngame", "exe": "game.exe", "name": "SomeGame",
            "sec": 1200, "title": "", "start": "13:00", "end": "13:20", "next": False}]
    real_items = server.name_items
    try:
        server.name_items = lambda c, d, dt: list(one)

        st = server.english_status(cfg, data, "2026-12-17", now=datetime(2026, 12, 17, 22, 0))
        ck("22:00 还没到点 → ready 不成立", st["ready"] is False, st)
        ck("但有英文名 → any 成立", st["any"] is True and st["names"]["count"] == 1, st)

        st = server.english_status(cfg, data, "2026-12-17", now=datetime(2026, 12, 17, 23, 40))
        ck("23:40 到点 → ready", st["ready"] is True, st)
        ck("名字给出来（通知里要念）", st["names"]["names"] == ["SomeGame"], st["names"])
        ck("今天没日记 → 日记那块是空的", st["diary"] == {"date": "", "words": []}, st["diary"])

        with open(os.path.join(data, "diary", "2026-12-16.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "t", "text": "晚上玩了 Some Game Title。"}, f,
                      ensure_ascii=False)
        st = server.english_status(cfg, data, "2026-12-17", now=datetime(2026, 12, 17, 23, 40))
        ck("今天没日记 → 看昨天那篇", st["diary"]["date"] == "2026-12-16", st["diary"])
        ck("日记里的英文词按出现顺序", st["diary"]["words"] == ["Some", "Game", "Title"],
           st["diary"])

        with open(os.path.join(data, "diary", "2026-12-17.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "t", "text": "今天开了 Steam。"}, f, ensure_ascii=False)
        st = server.english_status(cfg, data, "2026-12-17", now=datetime(2026, 12, 17, 23, 40))
        ck("今天的日记有英文 → 优先报今天",
           st["diary"]["date"] == "2026-12-17" and st["diary"]["words"] == ["Steam"],
           st["diary"])

        server.name_items = lambda c, d, dt: []
        st = server.english_status(cfg, data, "2026-12-20", now=datetime(2026, 12, 20, 23, 40))
        ck("没英文名、也没日记英文 → any 不成立", st["any"] is False and st["ready"] is True, st)

        # 改过名（在 overrides 里）→ 不再是「英文名」
        server.name_items = lambda c, d, dt: list(one)
        with open(os.path.join(ndir, "overrides.json"), "w", encoding="utf-8") as f:
            json.dump({"unknowngame": "玩某游戏"}, f, ensure_ascii=False)
        server._OV_CACHE["mtime"] = -1.0
        st = server.english_status(cfg, data, "2026-12-17", now=datetime(2026, 12, 17, 23, 40))
        ck("改过名的程序不再算英文名", st["names"]["count"] == 0, st["names"])
    finally:
        server.name_items = real_items
        server._OV_CACHE["mtime"] = -1.0


    print("\n【三】托盘：到点弹一次通知；弹不出去就退回直接开界面")
    tray.ENGLISH_MARK = os.path.join(tmp, ".english-reminded")
    tray.TRAY_LOG = os.path.join(tmp, "tray.log")
    tray.port_open = lambda port, timeout=0.4: True
    tray.can_notify = lambda state=None: True
    tray.toast_enabled = lambda: False
    real_today = tray.dayclock.today

    rt = tray.Runtime({"server_port": 45231, "day_start": "08:00", "fill_time": "23:30"})
    opened = []
    rt.open_english = lambda d="": opened.append(d)
    calls = []
    rt.notifier = lambda t, x, d="": (calls.append((t, x, d, rt._notify_kind)), True)[1]

    try:
        tray.dayclock.today = lambda cfg, now=None: "2026-12-17"
        rt._english_status = lambda d: {
            "date": "2026-12-17", "ready": True,
            "names": {"count": 2, "names": ["WorkBuddy", "steam"]},
            "diary": {"date": "2026-12-16", "words": ["Some", "Game"]}, "any": True}

        ck("到点、有英文 → 弹通知", rt._maybe_remind_english() is True)
        ck("标题带个数", calls[0][0] == "今天还有 2 个英文名没改", calls[0])
        ck("正文念了名字、也提了日记里的英文",
           "WorkBuddy" in calls[0][1] and "Some" in calls[0][1], calls[0][1])
        ck("带的是今天（点通知知道改哪天）", calls[0][2] == "2026-12-17")
        ck("弹的那一刻 kind=english", calls[0][3] == "english")
        ck("弹完 kind 还原回 fill（别影响补全那条）", rt._notify_kind == "fill")
        ck("同一天第二次 → 不再弹", rt._maybe_remind_english() is False and len(calls) == 1)

        tray.dayclock.today = lambda cfg, now=None: "2026-12-18"
        rt._english_status = lambda d: {"date": "2026-12-18", "ready": False,
                                       "names": {}, "diary": {}, "any": False}
        ck("没到点 → 不动", rt._maybe_remind_english() is False and len(calls) == 1)

        rt._english_status = lambda d: {"date": "2026-12-18", "ready": True,
                                       "names": {"count": 0, "names": []},
                                       "diary": {"date": "", "words": []}, "any": False}
        ck("到点但没英文 → 不动", rt._maybe_remind_english() is False)

        rt._english_status = lambda d: {
            "date": "2026-12-18", "ready": True,
            "names": {"count": 0, "names": []},
            "diary": {"date": "2026-12-17", "words": ["Some"]}, "any": True}
        ck("只有日记英文 → 也弹", rt._maybe_remind_english() is True)
        ck("这条标题说日记、打开落在日记那天",
           calls[1][0] == "日记里有英文" and calls[1][2] == "2026-12-17", calls[1])

        tray.dayclock.today = lambda cfg, now=None: "2026-12-19"
        rt.notifier = None
        rt._english_status = lambda d: {
            "date": "2026-12-19", "ready": True,
            "names": {"count": 1, "names": ["steam"]},
            "diary": {"date": "", "words": []}, "any": True}
        ck("没有通知通道 → 直接开界面", rt._maybe_remind_english() is True
           and opened == ["2026-12-19"], opened)

        tray.dayclock.today = lambda cfg, now=None: "2026-12-20"
        def boom(*a, **k):
            raise RuntimeError("通知炸了")
        rt.notifier = boom
        rt._english_status = lambda d: {
            "date": "2026-12-20", "ready": True,
            "names": {"count": 1, "names": ["steam"]},
            "diary": {"date": "", "words": []}, "any": True}
        ck("通知抛异常 → 不炸线，退回直接开界面",
           rt._maybe_remind_english() is True and opened[-1] == "2026-12-20", opened)

        tray.dayclock.today = lambda cfg, now=None: "2026-12-21"
        tray.can_notify = lambda state=None: False
        rt.notifier = lambda t, x, d="": (calls.append((t, x, d, "x")), True)[1]
        n_before = len(calls)
        rt._english_status = lambda d: {
            "date": "2026-12-21", "ready": True,
            "names": {"count": 1, "names": ["steam"]},
            "diary": {"date": "", "words": []}, "any": True}
        ck("全屏游戏占着 → 先压着（不弹、不记戳）", rt._maybe_remind_english() is False
           and len(calls) == n_before)
        tray.can_notify = lambda state=None: True
        ck("退出全屏后再看 → 弹出来了（没被压死）",
           rt._maybe_remind_english() is True and len(calls) == n_before + 1)

        tray.dayclock.today = lambda cfg, now=None: "2026-12-22"
        tray.port_open = lambda port, timeout=0.4: False
        ck("服务没起来 → 不问（下一分钟再说）", rt._maybe_remind_english() is False)
    finally:
        tray.dayclock.today = real_today

    print("\n【四】通知去哪：补全照旧、英文走英文名卡")
    tt = tray.Tray.__new__(tray.Tray)
    tt.rt = rt
    tt.taskbar_created = 0
    tt._notify_date = ""
    tt._notify_kind = "fill"
    rt._notify_kind = "english"
    tt.popup = lambda t, x: True
    tt.balloon = lambda t, x: False
    tt._deliver("今天还有 1 个英文名没改", "steam，点这里改成中文", "2026-12-17")
    ck("_deliver 记下这条是英文提醒", tt._notify_kind == "english", tt._notify_kind)
    ck("_deliver 记下是哪一天", tt._notify_date == "2026-12-17")

    went = []
    rt.open_english = lambda d="": went.append(("english", d))
    rt.remind_fill = lambda d="", **k: went.append(("fill", d))
    tt._on_message(0, tray.WM_TRAY, 0, tray.NIN_BALLOONUSERCLICK)
    ck("点英文提醒通知 → 去开英文名卡", went == [("english", "2026-12-17")], went)
    tt._notify_kind = "fill"
    tt._on_message(0, tray.WM_TRAY, 0, tray.NIN_BALLOONUSERCLICK)
    ck("点补全通知 → 照旧去补全", went[-1] == ("fill", "2026-12-17"), went)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print(f"全部通过（共 {OK} 项）")
