# -*- coding: utf-8 -*-
"""「一天」从几点算起 —— 全项目只有这一处定义。

    from ui import dayclock
    dayclock.today(cfg)                  # 现在算哪一天（夜里还是前一天）
    dayclock.day_of(datetime.now(), cfg) # 某个时刻属于哪一天
    dayclock.bounds("2026-11-06", cfg)   # 这一天的时间区间

为什么要有这个模块（2026-11-07，用户）：
    「我玩一个游戏从晚上22点玩到第二天1点，这个日记不会记录22点到24在玩啥，
      而是没有记录……我认为这个是因为把00:00当成第二天了」。

    他说对了一半：存储没按 00:00 切（一条记录按开始时间整条存进当天文件），
    但**显示**是按 00:00 切成两天的 —— 22:00→00:40 那条在 11-06 显示成
    「21:50 – 23:59」，又在 11-07 长出一条「00:00 – 00:40」的尾巴。
    对看表的人来说，那一晚被劈成了两天两行。

    改法：一天 = `day_start`（默认 08:00）到次日同一钟点。
    夜里 00:36 打开软件，看到的仍然是「昨天」那一页 —— 这也是
    ActivityWatch 的做法（它的 `startOfDay` 默认 04:00，理由一模一样）。

★ 一条铁律：**"今天是哪天"只能问这里。**
  ActivityWatch 为一个 bug 写过一整篇：Android 小组件按 00:00 算今天、
  网页版按 04:00 算，同一份数据一个报 2 小时 20 分、一个报 34 分钟。
  所以别在别处再写一次 `datetime.now().strftime("%Y-%m-%d")`。
"""

from datetime import datetime, timedelta

DEFAULT_START = "08:00"      # 起床钟点。配置里 day_start 没填或填歪了就用它
DAY_MIN = 24 * 60


def start_min(cfg: dict) -> int:
    """一天从零点起第几分钟开始（08:00 → 480）。填歪了退回 08:00。"""
    text = str((cfg or {}).get("day_start") or "").strip().replace("：", ":")
    h, _, m = text.partition(":")
    try:
        hh, mm = int(h), int(m or 0)
    except (TypeError, ValueError):
        hh, mm = 8, 0
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        hh, mm = 8, 0
    return hh * 60 + mm


def day_of(when: datetime, cfg: dict) -> str:
    """这个时刻属于哪一天（YYYY-MM-DD）。

    08:00 之前算前一天 —— 凌晨一点还在玩，那也是"昨天"的账。
    """
    smin = start_min(cfg)
    return (when - timedelta(minutes=smin)).strftime("%Y-%m-%d")


def today(cfg: dict, now: datetime = None) -> str:
    """现在是哪一天（同上，只是省得每次传 now）。"""
    return day_of(now or datetime.now(), cfg)


def shift(date: str, days: int) -> str:
    """日期加减几天。格式不对就原样返回 —— 别为一条坏数据抛异常。"""
    try:
        d = datetime.strptime(date, "%Y-%m-%d") + timedelta(days=days)
    except (TypeError, ValueError):
        return date
    return d.strftime("%Y-%m-%d")


def bounds(date: str, cfg: dict):
    """这一天的起止时刻：(date@day_start, 次日@day_start)。"""
    try:
        base = datetime.strptime(date, "%Y-%m-%d")
    except (TypeError, ValueError):
        base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = base + timedelta(minutes=start_min(cfg))
    return t0, t0 + timedelta(minutes=DAY_MIN)


def min_of_day(when: datetime, cfg: dict) -> int:
    """这个时刻是"这一天里的第几分钟"（0 = day_start，最大 1439）。

    提醒、空档这些都要用它：23:30 提醒 = 930，凌晨 00:30 也是 990，
    都在 0–1440 里面，不用再管跨不跨零点。
    """
    smin = start_min(cfg)
    m = when.hour * 60 + when.minute - smin
    return m + DAY_MIN if m < 0 else m

