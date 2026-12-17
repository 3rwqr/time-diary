"""进程会话表：一次「某个进程开着」= 一行。整个软件的事实底座。

数据是怎么流进来的：

    采集器（recorder）每换一次窗口写一条 data/YYYY-MM-DD.jsonl
      → **这里**读成会话：哪个进程、几点开始、几点结束、多久、算哪一天
      → 日记（server.build_day）：把会话**修饰**成表格行 ——
            换成「玩单机游戏」这种说法、挨得近的碎片合成一条、贴上手记、
            扣掉用户删掉的行、算合计和分布
      → 搜索（server.search_span）：把会话**修饰**成一块块方块 ——
            只按进程归堆，名字用进程本名（「单机游戏」「短视频」），
            不并同类、不贴手记

★ 为什么要立这一层（用户 2026-11-08 定）：

  「按进程分，短视频就叫短视频，单机游戏叫单机游戏，不要按日记上。这里的数据也是从
   进程时间获取的，日记上也是，只是日记还获取开始和结束时间。你的内部应该有
   一个自己的表，需要记录的进程开始时间，结束时间，时长，当时的现实时间都
   记好，之后日记和这个搜索都是根据这个表进行修饰的。」

  在这之前，搜索是**借 build_day 的产物**算的 —— 那是日记的成品：名字已经按
  日记的口径改过（「玩单机游戏」「看视频」「玩游戏」），碎片合过、手记贴过、
  删掉的行扣过。于是搜索页上出现的是日记的词，不是进程的词。

  立了这张表之后，两个页面各自修饰，互不干扰：

    | | 日记 | 搜索 |
    |---|---|---|
    | 名字 | 「玩单机游戏」「看视频」（带动词，像一句话） | 「单机游戏」「视频站」（就是程序） |
    | 合并 | 挨得近的碎片合成一条，小碎片并进邻行 | 不合并，一个 exe 一块 |
    | 手记 | 贴进表格 | 不进图，只在摘要报总数 |
    | 删行/改时间 | 生效 | **不生效**（见下） |

  ★ 「删行/改时间不影响搜索」不是漏了，是两件事：
    日记是「我确认过的账」，搜索是「进程实际记到了什么」。
    用户在日记里删掉一行，意思多半是「这条记错了、别算进今天的账」，
    不代表「这台机器没开过这个窗口」。所以搜索仍然照实画。
    要是哪天他想让搜索也听改动，那是另一个开关，不是把两层又揉回一层。

字段（一行）：
    sid      采集器给的记录号（md5(exe|start)），改时间/删行都靠它认人
    exe      完整路径
    app      采集时起的名字（可能已经是旧说法，别直接显示）
    name     进程本名（查 names/programs.json；查不到退回 exe 文件名）
    start    开始时刻（datetime，真实世界里的一刻）
    end      结束时刻（datetime；还没结束就是 None）
    sec      时长（秒）
    day      归属日 2026-11-06 —— 按 day_start 算，凌晨 1 点仍算前一天
    title / titles   窗口标题（具体在干什么，只有日记用得上）
"""

import os
from datetime import datetime, timedelta

import store.store as store
import ui.dayclock as dayclock
from naming.resolver import normalize_exe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAM_PATH = os.path.join(ROOT, "names", "programs.json")

_PROG_CACHE = {"mtime": -1.0, "map": {}}


# ---------------- 时间 ----------------

def _as_dt(text):
    """ISO 时间戳 → datetime；解析不了返回 None（文件是可以手改的）。"""
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


# ---------------- 进程本名 ----------------

def _programs() -> dict:
    """{规范化 exe 名: 进程本名}。文件改了（mtime 变）自动重读。

    ★ 不做进程级缓存：这张表很小（几十条），读一次文件比维护失效逻辑便宜。
      而 mtime 一变就必须重读 —— 用户改完名字会立刻刷新页面看效果，
      读到旧值他会以为改错了（dictionary 那边踩过这个坑）。
    """
    try:
        mtime = os.path.getmtime(PROGRAM_PATH)
    except OSError:
        return {}
    if mtime != _PROG_CACHE["mtime"]:
        try:
            import json
            with open(PROGRAM_PATH, encoding="utf-8") as f:
                _PROG_CACHE["map"] = (json.load(f) or {}).get("map", {})
            _PROG_CACHE["mtime"] = mtime
        except (OSError, ValueError):
            pass
    return _PROG_CACHE["map"]


def program_name(exe_path: str, app: str = "") -> str:
    """这个进程叫什么。查 names/programs.json，查不到用 exe 文件名。

    ★ 为什么不用记录里的 `app` 做主来源：那是**采集时**按当时的名字表写的，
      里面是「玩单机游戏」「刷短视频」「看视频」这类带动词的说法（词典就是这么定义的）。
      搜索页要的是进程本身，所以先查本名表。
    ★ 也不用 overrides.json（用户改的显示名）：那份是给日记用的，
      改了「gameb → 玩肉鸽游戏」，搜索页不该跟着变成那句话。
    ★ 都查不到才退回 exe 文件名（`gameb.exe` → `gameb`）——
      至少是个真名字，比空着强；用户看到不对，往 programs.json 加一行就好。
    """
    base = os.path.basename(exe_path or "")
    key = normalize_exe(base)
    got = _programs().get(key) if key else None
    if got:
        return got
    if base:
        return base[:-4] if base.lower().endswith(".exe") else base
    return app or "（未知）"


# ---------------- 读会话 ----------------

def _attach(s: dict, start, end, cfg: dict) -> dict:
    """把一条原始记录变成会话表的一行。"""
    en = end
    sec = max(0.0, (en - start).total_seconds()) if en else 0.0
    return {
        "sid": s.get("sid") or s.get("start"),
        "exe": s.get("exe", ""),
        # exe 的规范键（小写、去掉 .exe 和分隔符，见 naming/resolver）：
        # names/programs.json 就是按这个键查的，搜索页「按名字找」也拿它当
        # 一个可匹配的名字 —— 用户可能打 gamea，也可能打 单机游戏。
        "exe_key": normalize_exe(os.path.basename(s.get("exe", "") or "")),
        "app": s.get("app", ""),
        "name": program_name(s.get("exe", ""), s.get("app", "")),
        "start": start,
        "end": en,
        "sec": sec,
        "day": dayclock.day_of(start, cfg),
        "title": s.get("title", ""),
        "titles": s.get("titles") or ([s["title"]] if s.get("title") else []),
    }


def for_day(cfg: dict, data_dir: str, date: str) -> list:
    """这一天（`day_start` → 次日同一钟点）的原始记录，**裁到边界内**。

    这是日记要的样子：一天一页，超出这天的部分归前一天。

    ★ 2026-11-07 改的（用户：「我玩一个游戏从晚上22点玩到第二天1点，
      这个日记不会记录22点到24，而是没有记录……因为把00:00当成第二天了」）。

      旧做法是**按 00:00 劈开**：22:00→00:40 那条，在 11-06 裁成
      「22:00–23:59」，再在 11-07 造一条「00:00–00:40」的尾巴（sid 加个 `~`）。
      账没错，可对看表的人来说那一晚被劈成了两天两行 —— 他要的是
      「22 点玩到 1 点」就是一条。

      现在一天从 `day_start`（默认 08:00）算起：11-06 这一天 =
      11-06 08:00 → 11-07 08:00。那条记录整条落在里面，一行、三小时四十分。

    ★ 为什么还读两个文件：存储没动（还是按**开始时间**写进当天文件），
      所以 11-07 00:36 开始的那段在 `2026-11-07.jsonl` 里，但它属于
      11-06 这一天。跨点读取，别搬历史数据。

    ★ 返回的时间是**字符串**（"2026-11-06T23:41:00"），不是 datetime：
      日记那张表把它切 `[11:16]` 当「23:41」显示，格式一直是这样。
      搜索要算时长，用的是下面的 `in_range`，那边给 datetime。
    """
    t0, t1 = dayclock.bounds(date, cfg)
    out = []
    for src in (date, dayclock.shift(date, 1)):
        for s in store.read_day(data_dir, src):
            st = _as_dt(s.get("start"))
            if st is None or st >= t1:
                continue
            end_raw = s.get("end")
            en = _as_dt(end_raw) if end_raw else None
            if en is not None and en <= t0:
                continue                     # 全在昨天：昨天那一页会显示它
            a = max(st, t0)
            b = min(en, t1) if en is not None else None
            item = dict(s)
            item["start"] = a.isoformat(timespec="seconds")
            item["end"] = None if en is None else b.isoformat(timespec="seconds")
            out.append(item)
    return out


def in_range(cfg: dict, data_dir: str, d0, d1) -> list:
    """[d0, d1] 这些天里的会话，**整条给，不裁边界**。

    ★ 和 for_day 的区别就是「裁不裁」：
      日记是一天一页，22:00→次日 01:00 那种必须归到某一天，所以裁。
      搜索问的是「这段时间时间花在哪」，一条会话就是一整件事，
      裁了会让两个进程各少一截、块的大小跟着失真。

    ★ 筛的是**归属日**（start 落在 d0@day_start → d1+1@day_start）：
      11-08 07:00 开始的那条属于 11-07，查 11-02→11-08 时它在里面，
      查 11-08→11-08 时不在 —— 和日记的「一天从 08:00 算起」是同一把尺子。

    ★ 还在进行中的会话（end 为 None）：算到此刻，但不超过范围上界 ——
      不然查一个上个月的范围，会有块把「到现在为止」都算进去。
    """
    t0 = dayclock.bounds(d0.strftime("%Y-%m-%d"), cfg)[0]
    t1 = dayclock.bounds(d1.strftime("%Y-%m-%d"), cfg)[1]
    now = datetime.now()
    out, seen = [], set()
    day = d0
    # 读到 d1+1：11-08 这一天要一直到 11-09 08:00，凌晨那几小时的记录
    # 在 11-09 的文件里（存储按开始时间写）。
    while day <= d1 + timedelta(days=1):
        for s in store.read_day(data_dir, day.strftime("%Y-%m-%d")):
            st = _as_dt(s.get("start"))
            if st is None or st < t0 or st >= t1:
                continue
            key = s.get("sid") or s.get("start")
            if key in seen:
                continue
            seen.add(key)
            en = _as_dt(s.get("end")) if s.get("end") else None
            if en is None:
                en = min(now, t1)
            if en <= st:
                continue                      # 零长（采集器抖了一下），不算
            out.append(_attach(s, st, en, cfg))
        day += timedelta(days=1)
    out.sort(key=lambda r: r["start"])
    return out
