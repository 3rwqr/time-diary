"""界面层的本地服务器。只监听 127.0.0.1，不对外开端口。

★ 「不联网」这句话从 2026-11-02 起有了一个例外：写日记（`/api/diary`）。
  它只在用户按下按钮、或者每天自动写的那一次，往**他自己配的**模型接口打一个请求；
  没填 Key 就一次都不发。除此之外这个进程仍然只跟本机打交道。

接口（给 ui/static/app.js 用，也方便你以后自己写别的界面）：
  GET  /api/config               当前配置 + 设置项说明（哪些能改、什么类型、什么范围）
  POST /api/config               改设置，body 是 {键: 新值}，只改传上来的键
  POST /api/restart-collector    请托盘把采集器重开一遍（改了要重启的设置之后点）
  GET  /api/day?date=YYYY-MM-DD  那一天的记录
  GET  /api/month?ym=YYYY-MM     哪些天有记录（月历上的小圆点）
  GET  /api/scenery?date=YYYY-MM-DD  那一天用的照片：整页一张 + 总结区两张卡各一张（每天固定）
  GET  /api/diary?date=YYYY-MM-DD 那一天的日记（没有就 {"diary": null}）
  POST /api/diary                写：body {date} 现在生成一篇（会真的打模型接口）；
                                 body {date, op:"save", text} 存他手改的正文（2026-11-02 深夜加）
  GET  /api/fill?date=YYYY-MM-DD 今晚要不要提醒、还有哪几段是空的
  GET  /api/names?date=YYYY-MM-DD 这一天还有哪几个程序的名字是英文、还没定
  GET  /api/names/pending         刚才那条英文提醒是要改哪一天（只读、几分钟过期）
  GET  /api/english/remind?date=YYYY-MM-DD 今晚要不要提醒英文（到点没有、今天几个英文名、日记里几个英文词）
  POST /api/names                body {date, op:"save", key, name} 改成中文
                                 body {date, op:"ignore", key} 以后不问
                                 body {date, op:"asked"} 今天别自动弹了
  POST /api/names/pending        body {date} 托盘点了英文提醒：页面翻到那天、亮出那张卡
  GET  /api/net                  有没有网（能不能连上模型那台机器）
  GET  /bgphoto/<文件名>           img/背景 里的照片
  GET  /api/events               一条长连接（SSE）：样式或脚本改了就推一声，页面自己刷新

写配置的三条纪律：
  1. 只改 config_schema.FIELDS 里声明过、且不是 readonly 的键（白名单）
  2. 先校验再落盘，任何一项不合法整个请求都不生效（不会写一半）
  3. 原子替换：先写 .tmp 再 os.replace，中途断电不会留下半个文件

重启采集器为什么要绕一圈：采集器是托盘进程的子进程，只有托盘手里有它的
句柄、能让它先收尾再拉起。这边只能递一个信号文件（logs/.restart），
托盘处理完写回执（logs/.restarted），凭 id 认是同一件事。
"""

import json
import os
import queue
import random
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote, quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store.store as store  # noqa: E402
import ui.config_schema as schema  # noqa: E402
import ui.dayclock as dayclock  # noqa: E402
from bootstrap import ensure_config, read_version  # noqa: E402
import ui.diary as diary  # noqa: E402
import ui.diary_rule as diary_rule  # noqa: E402
import ui.edits as edits  # noqa: E402
import ui.fill as fill  # noqa: E402
import ui.names as names_mod  # noqa: E402
import ui.notes as notes  # noqa: E402
import ui.sessions as sessions  # noqa: E402
from naming import detail as detail_mod  # noqa: E402
from naming.resolver import normalize_exe  # noqa: E402

CONFIG_PATH = os.path.join(ROOT, "config", "config.json")
STATIC_DIR = os.path.join(ROOT, "ui", "static")

# 合并两句话时，「一小句」按这些标点切（见 _segs）。含全角/半角两种，
# 记录是中文写的，但别的工具导进来可能是半角。
_SEG_RE = re.compile(r"([；;，,、])")

# 整页背景用的那批照片（用户放在这里的原图，不在 static 里 —— 它们属于素材，
# 不属于前端代码；而且以后换图只要往这个文件夹丢，不用改任何代码）。
BG_DIR = os.path.join(ROOT, "img", "背景")
BG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".avif")
SCENE_FILE = "scenery.json"     # 「哪一天用哪张」的账本，落在 data 目录里
SCENE_LOCK = threading.Lock()   # 两个标签同时问同一天时排队，别各选一张
# 总结区里各自带背景的两张卡（2026-11-02 深夜加的）。名字要和前端
# Scenery.paintCard(el, slot) 里的 slot 一模一样 —— 两边靠这个字符串对上。
# ★ 2026-11-03 深夜：「补全日记」那条提示栏也要一张当天的照片 ——
#   用户的原话是「这个提示栏的背景和日记区的背景一样随机」。它和那两张卡
#   是同一套规则（第一天随机选、之后永远同一张、三张尽量不撞）。
SCENERY_SLOTS = ("diary", "add", "fill")
MAX_BODY = 64 * 1024          # 设置请求不可能这么大，超了直接拒
CFG_LOCK = threading.Lock()    # 两个请求同时改配置时排队，不互相覆盖

# 与托盘约定的信号文件（路径要和 tray.py 里的一致）
RESTART_FILE = os.path.join(ROOT, "logs", ".restart")
RESTARTED_FILE = os.path.join(ROOT, "logs", ".restarted")
RESTART_WAIT = 15.0            # 等托盘回执的上限：超了就明确说"没回应"
RESTART_LOCK = threading.Lock()  # 两个标签同时点，排队，别互抢信号文件

# 采集器开工时写的「我读到的配置」（路径要和 collector/recorder.py 一致）
CFG_LOADED_PATH = os.path.join(ROOT, "logs", ".cfg-loaded.json")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
}


def _as_dt(text):
    """ISO 时间戳 → datetime；解析不了返回 None（文件是可以手改的）。"""
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


def span_bounds(start: str, end):
    """一行的起止时刻 (datetime, datetime)；解析不了、或者等于零长，返回 None。

    end 为空 = 这一行还在进行中，算到此刻。用完整时间戳相减而不是拿
    "23:55" 这种时分相减：跨午夜的那一行（23:55 -> 00:10）减出来是负的，
    看着像零，其实真有 15 分钟。数据里存的是带日期的完整时间，直接减就对。
    """
    try:
        t0 = datetime.fromisoformat(start)
    except (TypeError, ValueError):
        return None
    if end:
        try:
            t1 = datetime.fromisoformat(end)
        except (TypeError, ValueError):
            t1 = datetime.now()
    else:
        t1 = datetime.now()
    return (t0, t1) if t1 > t0 else None


def span_sec(start: str, end) -> int:
    """这一行占了多少秒（单看它自己，不管别的行）。"""
    b = span_bounds(start, end)
    return int((b[1] - b[0]).total_seconds()) if b else 0


def merge_span(bounds) -> int:
    """把一堆时间区间合并起来，返回去重后的总秒数。

    ★ 这个函数不是"优化"，是**必须**。
    采集器记的是"窗口开着"的时间，不是"你在看它"的时间：同一时刻开着
    浏览器、微信、编辑器，就会有三条记录并行。直接相加会得出 10-29 那种
    "一天 38 小时"的数（实测：相加 38.55 小时，真实跨度 12.81 小时）。
    合并不改变任何一条记录，只是回答"这一天记到的时间跨度有多长"，
    它永远不会超过 24 小时。
    """
    iv = sorted(b for b in bounds if b and b[1] > b[0])
    total = 0.0
    cur0 = cur1 = None
    for a, b in iv:
        if cur1 is None:
            cur0, cur1 = a, b
        elif a <= cur1:              # 和当前这段叠着（或正好接上）→ 往后延
            cur1 = max(cur1, b)
        else:
            total += (cur1 - cur0).total_seconds()
            cur0, cur1 = a, b
    if cur1 is not None:
        total += (cur1 - cur0).total_seconds()
    return int(total)


# 用户自己改过的程序名（names/overrides.json）。
# ★ 为什么要在**读数据**的时候再套一次：账本里存的是采集当时的名字，
#   后来改了名（「videob新」→「看番」），历史记录不会自己变 —— 翻上个月
#   还是那个怪名字。改名本来就该追溯，所以这里查一次表。
#   新记录那边由 collector/recorder.py 的 NameResolver 负责，两边查的是同一个文件。
OVERRIDE_PATH = os.path.join(ROOT, "names", "overrides.json")
_OV_CACHE = {"mtime": -1.0, "map": {}}


def _overrides() -> dict:
    """{规范化后的 exe 名: 显示名}。文件改了（mtime 变）自动重读。"""
    try:
        mtime = os.path.getmtime(OVERRIDE_PATH)
    except OSError:
        return {}
    if mtime != _OV_CACHE["mtime"]:
        try:
            with open(OVERRIDE_PATH, encoding="utf-8") as f:
                _OV_CACHE["map"] = json.load(f) or {}
            _OV_CACHE["mtime"] = mtime
        except (OSError, ValueError):
            pass
    return _OV_CACHE["map"]


# 内置词库（names/dictionary.json）。
# ★ 2026-11-04：以前这里只查 overrides，于是"往词典里补一个名字"只影响**新**记录，
#   翻旧的还是老样子 —— 用户实测到的样子是同一个程序两天两个名字。
#   词典和 overrides 都是名字表，读数据时就该按**现在**的表算，不该看它当年叫什么。
DICT_PATH = os.path.join(ROOT, "names", "dictionary.json")
_DICT_CACHE = {"mtime": -1.0, "map": {}}


def _dictionary() -> dict:
    """{规范化后的 exe 名: 显示名}。文件改了（mtime 变）自动重读。"""
    try:
        mtime = os.path.getmtime(DICT_PATH)
    except OSError:
        return {}
    if mtime != _DICT_CACHE["mtime"]:
        try:
            with open(DICT_PATH, encoding="utf-8") as f:
                _DICT_CACHE["map"] = (json.load(f) or {}).get("map", {})
            _DICT_CACHE["mtime"] = mtime
        except (OSError, ValueError):
            pass
    return _DICT_CACHE["map"]


def renamed(exe_path: str, app: str) -> str:
    """按现在的名字表把旧名字换成现在叫的名字；两张表都没有就原样返回。

    优先级和采集时一致：overrides（你改的）> 词典（内置）。
    ★ 顺序不能反：overrides 是你亲手指定的，永远压过内置词库。
    """
    key = normalize_exe(os.path.basename(exe_path or ""))
    if not key:
        return app
    ov = _overrides()
    if key in ov:
        return ov[key]
    return _dictionary().get(key, app)


def names_path(cfg: dict) -> str:
    """名字表在哪个文件夹（`names/`）。"""
    return os.path.join(ROOT, cfg.get("names_dir") or "names")


def name_items(cfg: dict, data_dir: str, date: str) -> list:
    """这一天里"还该问一句"的程序（用户 2026-12-12 第六十八轮）。

    ★ 为什么不从 build_day 的 rows 里取：那些行已经按程序合并过、按时段概括过，
      一行里可能并着好几个程序（「A、B」），拆不出"这个 exe 用了多久"。
      这里要的是**按 exe 的原始账**，所以走 sessions，和 build_day 的入口同一个。

    ★ 名字用 `renamed()` 算（不是记录里的 app）：他要改的就是屏幕上那个名字。
      词典/他改过的名字都在里面生效，所以一个已经叫「逛Steam」的程序不会来烦他。
    """
    out = []
    for s in _sessions_for_day(cfg, data_dir, date):
        exe = s.get("exe", "") or ""
        end = s.get("end")
        b = span_bounds(s.get("start"), end)
        out.append({
            "key": normalize_exe(os.path.basename(exe)),
            "exe": os.path.basename(exe),
            "name": renamed(exe, s.get("app", "")),
            "sec": span_sec(s.get("start"), end),
            "title": s.get("title", "") or "",
            # 卡片上要照原样画出那一段：几点到几点、有没有跨过午夜。
            "start": s["start"][11:16],
            "end": end[11:16] if end else "",
            "next": bool(b and b[1].date() != b[0].date()),
        })
    return out


def name_status(cfg: dict, data_dir: str, date: str) -> dict:
    """「这一天还有几个英文名没定」的完整状态：接口和自动弹窗都看这一份。"""
    ndir = names_path(cfg)
    decided = set(_overrides()) | set(names_mod.load_skip(ndir))
    items = names_mod.pending(name_items(cfg, data_dir, date), decided)
    st = names_mod.load_state(data_dir, date)
    return {
        "date": date,
        "items": items,
        "asked": st["asked"],
        "saved": st["saved"],
        "ignored": st["ignored"],
        # "这一天过完了没有"：没过完就不自动弹（他要的是"总结后"）。
        # 判据和日记那边同一条：被总结的那段时间过完了没有（见第七十七层）。
        "done": date < dayclock.today(cfg),
        "total": len(items),
    }


def english_status(cfg: dict, data_dir: str, date: str, now=None) -> dict:
    """晚上那条「有英文要改一下」的提醒要看的两件事（2026-12-17 加）。

    ① 英文程序名——今天还有几个程序的名字是英文、没定过。和「英文名改中文」
       那张卡**同一份判据**（name_status / names_mod.pending），不另立一套。
    ② 日记里的英文——今天写了日记就看今天，否则看昨天那篇（每天自动写的那篇
       是第二天早上才出来的，所以晚上通常查到的是昨天）。标题和正文里只要出现
       英文单词（见 diary.english_words）就算。

    `ready`：到没到「晚上那个钟点」。跟补全提醒同一个 fill_time，托盘拿它决定弹不弹；
    白天不提醒——那时今天的名字还在变（新程序随时冒出来）。
    """
    now = now or datetime.now()
    today = dayclock.today(cfg, now)
    ndir = names_path(cfg)
    decided = set(_overrides()) | set(names_mod.load_skip(ndir))
    items = names_mod.pending(name_items(cfg, data_dir, date), decided)
    names = [str(it.get("name") or "") for it in items if it.get("name")]

    d_date, d_words = "", []
    for d in (date, dayclock.shift(date, -1)):
        rec = diary.load(data_dir, d)
        if not rec:
            continue
        ws = diary.english_words(rec)
        if ws:
            d_date, d_words = d, ws
            break

    # 和 fill.status 的 due 同一条算法：把 fill_time 换成"从起床钟点算起的第几分钟"。
    # 填得比起床还早（比如 07:00）当成一起床就提醒，夹到 0。
    shift = fill.window(cfg)[0]
    rm = fill.remind_min(cfg) - shift
    if rm < 0:
        rm = 0

    return {
        "date": date,
        "ready": bool(today == date and dayclock.min_of_day(now, cfg) >= rm),
        "names": {"count": len(names), "names": names[:8]},
        "diary": {"date": d_date, "words": d_words[:8]},
        "any": bool(names or d_words),
    }


def pick_details(app: str, titles, exe_key: str = "") -> list:
    """把一条记录用过的所有窗口标题，洗成「具体在干什么」的几句话。

    一条记录里可能换过好几个标题：视频网站连着看了三个视频、听歌放了十来首。
    naming/detail.py 负责把每个标题剥成一句话（剥不出来的返回空），
    这里负责去重、按先来后到排好。**挑哪一个显示是展示层的事**，
    这一层只保证不丢。

    exe_key 给了，就多一条规矩：**他亲手改过名的程序，不再显示纯英文的标题**。
    ★ 为什么（2026-12-12，第六十八轮）：截图里那一行是
      「steam，Some Game Title」—— 前面那个 steam 是 exe 所在目录名（错），
      后面那串是游戏窗口标题（对，但也是英文）。他把前者改成「玩某游戏」，
      后者还挂在那儿，等于只改了一半。
      判据只对 overrides 生效（词典里的不算）：这两条都说明"这个程序的名字
      是他自己定的"，那这个程序吐出来的英文标题在他眼里就是同一个名字的第二遍。
      纯中文的标题、像文件名的、像网址的一律不动 —— 那是真内容。
    """
    hide_en = False
    if exe_key:
        ov = _overrides().get(exe_key)
        hide_en = bool(ov) and bool(re.search(r"[\u4e00-\u9fff]", ov))
    out = []
    for t in titles or []:
        got = detail_mod.detail(app, t)
        if not got or got in out:
            continue
        if hide_en and not re.search(r"[\u4e00-\u9fff]", got):
            continue
        out.append(got)
    return out


def merge_fragments(items, gap_sec: int):
    """把同一个程序、时间挨得近的碎片拼成一条。

    为什么要有这一步：门槛降到 30 秒之后，在几个程序之间来回切会留下
    几十条几十秒的记录，表格被撑得没法看。拼起来之后是
    「用WorkBuddy  13:14 – 13:40  12 分（3 段）」这样一行，一眼能看懂。

    ActivityWatch 里同样的东西叫 pulsetime + chunk_events_by_key：
    相邻两条同类事件，间隔不超过 pulsetime 就并成一条。

    ★ sec 必须是各段时长**相加**，不能拿「最后一段的结束 - 第一段的开始」。
      13:14 用 WorkBuddy、13:20 切去看视频、13:30 又切回来，拼成一条
      「13:14 – 13:40」的话跨度是 26 分钟，可其中只有 12 分钟真在用它。
      拿跨度当时长，等于把看视频那 14 分钟也记到 WorkBuddy 头上 ——
      这正是 10-29 那次算出「一天 38 小时」的同一个错误。所以：
      起止列显示跨度（让人看出这段时间一直在这个程序上打转），
      时长列显示累计（真实用了多久）。

    gap_sec 设 0 = 不合并，一段一行。
    """
    if gap_sec <= 0 or len(items) < 2:
        return items

    buckets = {}
    loose = []                          # 时间戳解析不出来的，不参与拼接，原样留着
    for it in items:
        if not it.get("_b"):
            loose.append(it)
            continue
        buckets.setdefault(it.get("exe") or it.get("app") or "?", []).append(it)

    out = list(loose)
    for arr in buckets.values():
        arr.sort(key=lambda it: it["_b"][0])
        cur = None
        best = 0.0          # 这条里最长那一段的时长，用来挑代表标题
        for it in arr:
            if cur is None:
                cur, best = dict(it), it["sec"]
                continue
            # 上一条的结束 → 这一条的开始，空了多久
            gap = (it["_b"][0] - cur["_b"][1]).total_seconds()
            if gap > gap_sec:
                out.append(cur)
                cur, best = dict(it), it["sec"]
                continue
            cur["end"] = it["end"]
            cur["_b"] = (cur["_b"][0], max(cur["_b"][1], it["_b"][1]))
            cur["sec"] += it["sec"]
            cur["ongoing"] = it["ongoing"]
            # 这一行现在代表哪几条原始记录 —— 用户删这一行、改这一行的时间，
            # 都要落到它们身上才对得上账（见 _apply_edits）。同样是新建列表：
            # cur 是浅拷贝，直接 += 会改到源 item 上。
            cur["sids"] = list(cur.get("sids") or []) + list(it.get("sids") or [])
            # 拼起来的每段都有自己看过的标题，合到一起留给展示层挑。
            # 必须新建一个列表：cur 是 dict(it) 的浅拷贝，直接 append
            # 会改到源 item（同一个列表被两条共享）。
            merged = list(cur.get("details") or [])
            for d in it.get("details") or []:
                if d not in merged:
                    merged.append(d)
            cur["details"] = merged
            if it["sec"] > best:      # 标题跟着最长的那一段走，别让 10 秒的片段抢走
                best = it["sec"]
                cur["app"], cur["title"] = it["app"], it["title"]
        if cur:
            out.append(cur)

    out.sort(key=lambda it: it["_b"][0] if it.get("_b") else datetime.min)
    return out


def merge_by_app(items, t_sec: float, keep=None):
    """一个程序累计待够 t_sec，才在表格上占一行 —— 2026-11-15 起唯一的显示规则。

    用户原话（2026-11-15）：
      「先用软件 A 两分钟，切了一下软件 B，又用了软件 A 三十分钟，写的时候先把
        30 和 2 加起来，A 用了 32 分钟，发现大于设置的值就写上去；开始时间是一
        开始那两分钟的开始时间，结束时间是 30 分钟后的结束时间。如果中途切软件
        B 的时候，B 的时间大于设置时长，就把 A 分成两段，前面 2 分钟小于设置
        时长就忽略，只记录后面 30 分钟。」

    所以判据只剩两句话：
      1. 同一个程序的多段，中间**没有**「够长的别的程序」、也没有「太久的空档」
         → 累加成一条：起止取第一段开始到最后一段结束，时长是各段相加。
      2. 累加后不够 t_sec → 整条不写（是**不写**，不是并进别人）。

    ★ 为什么空档也要有上限：A 上午用 10 分钟、晚上又用 10 分钟，中间十小时没
      人碰电脑 —— 那不叫"切了一下又切回来"，是两件事。上限就用 t_sec。
    ★ 为什么"墙"按**任何**程序算：一条 20 分钟的 B 自己就会成行，它当然把 A
      截成两段；反过来 2 分钟的 B 自己活不下来，也就没资格把 A 拦腰截断。
    ★ 丢掉的段不进合计。调用方要把丢掉的 sid 交给 _account 扣掉，否则
      "行加起来"和"合计"对不上 —— 那正是 11-04 用户抱怨过的那类问题。
    ★ keep 是"多短都得留"的 sid 集合（用户改过时间、写过说明的行）。
      不留的话他自己改过的那一行会凭空消失，改动也没地方落。

    t_sec 设 0 = 一段一行，谁都不丢。
    """
    if t_sec <= 0 or len(items) < 2:
        return items
    keep = keep or set()

    timed = [it for it in items if it.get("_b")]
    loose = [it for it in items if not it.get("_b")]
    # 「墙」：任何程序自己就够长的一段
    walls = [(it["_b"][0], it["_b"][1])
             for it in timed if (it.get("sec") or 0) >= t_sec]

    buckets = {}
    for it in timed:
        buckets.setdefault(it.get("exe") or it.get("app") or "?", []).append(it)

    out = list(loose)
    for arr in buckets.values():
        arr.sort(key=lambda it: it["_b"][0])
        cur = None
        best = 0.0
        for it in arr:
            if cur is None:
                cur, best = dict(it), it["sec"]
                # cur 是浅拷贝，sids 直接 += 会改到源 item 上 —— 新建一份
                cur["sids"] = list(it.get("sids") or [])
                # ★ 2026-11-15：记下这一行由**哪几段**拼成（每段一个 datetime 对）。
                #   表格上「16:35 – 18:18」只是首尾，中间那 8 段才是真实在场；
                #   页面要拿它画刻度条，让"看着叠着"变成"看得出是零碎的"。
                cur["_segs"] = [tuple(it["_b"])]
                continue
            end_prev = cur["_b"][1]
            start_it = it["_b"][0]
            blocked = (start_it - end_prev).total_seconds() > t_sec
            if not blocked:
                # 这段空档里有没有一条够长的别的程序横着
                for w in walls:
                    if w[1] > end_prev and w[0] < start_it:
                        blocked = True
                        break
            if blocked:
                out.append(cur)
                cur, best = dict(it), it["sec"]
                cur["sids"] = list(it.get("sids") or [])
                cur["_segs"] = [tuple(it["_b"])]
                continue
            cur["end"] = it["end"]
            cur["_b"] = (cur["_b"][0], max(cur["_b"][1], it["_b"][1]))
            cur["sec"] = (cur.get("sec") or 0) + (it.get("sec") or 0)
            cur["ongoing"] = it.get("ongoing")
            cur["_segs"] = list(cur.get("_segs") or []) + [tuple(it["_b"])]
            cur["sids"] = list(cur.get("sids") or []) + list(it.get("sids") or [])
            merged = list(cur.get("details") or [])
            for d in it.get("details") or []:
                if d not in merged:
                    merged.append(d)
            cur["details"] = merged
            if it["sec"] > best:      # 标题跟着最长那一段走，别让 10 秒的抢走
                best = it["sec"]
                cur["app"], cur["title"] = it["app"], it.get("title", "")
        if cur:
            out.append(cur)

    kept = []
    for it in out:
        if (it.get("sec") or 0) >= t_sec:
            kept.append(it)
        elif it.get("ongoing") or it.get("manual"):
            kept.append(it)           # 还没结束的、用户写的，不按长短判
        elif keep and (set(it.get("sids") or []) & keep):
            kept.append(it)           # 用户动过的那一行，多短都留
        # 其余：累计不够，整条不写（用户 2026-11-15 定的）
    kept.sort(key=lambda it: it["_b"][0] if it.get("_b") else datetime.min)
    return kept


# ⚠ 以下三级合并（group_episodes / merge_same_episodes / absorb_small）自
#   2026-11-15 起**不再被 build_day 调用** —— 用户把它们并成了一条规则
#   「最短写成一行」（见 merge_by_app）。留着是因为里面记着一堆踩过的坑
#   （重叠、跨午夜、时段行不能当碎片……），要回滚时照抄就有；纯看表格的人
#   可以整段跳过。
def group_episodes(rows, gap_sec: int, focus_sec: int, max_span_sec: int):
    """把「一小段一小段」的时间聚成一个**时段**，用一句话概括它讲了什么。

    上一级 `merge_fragments` 只拼同一个程序。可是真实的一天不长这样：你会
    刷两分钟短视频、切回来回两句、再刷三分钟 —— 表格上就是六七行「5 分」「8 分」
    「7 分」，看着全是细枝末节，重点被淹掉。

    这一级解决的就是这个：**一段时间里只在少数几个程序之间来回，就把整段
    当成一件事**，概括成「边刷短视频边用WorkBuddy」。

    ActivityWatch 和 RescueTime 都没有这一步：AW 的时间轴是横向彩条（好看但
    没法扫读），RescueTime 干脆只认「同一时刻唯一活动」。倒是 RescueTime 有个
    观察值得记：**40 分钟分散成 12 次打断，比一整块 40 分钟更糟** —— 所以
    「在几个程序之间跳」这件事本身就该被看见，而不是被拆成十几行藏起来。

    规则
    ----
    - **时间上重叠 → 一定并成一条。** 这是比长短更硬的判据：新数据同一时刻
      只有一条在账，两行能重叠，说明上一级把它们各自拼成了一条跨全程的长行
      （甲 09:00–09:27、乙 09:03–09:30），也就是你在两者之间来回切。
    - 一行本身就够长（≥ focus_sec）→ 它是重点，独立成行，同时充当分界墙。
      ★ 不管它排第几：排第一、排中间、排最后都独立。这两句话必须同时
        成立，只做前一半就会造出「20 分钟专注被后面 4 分钟淹掉」那种行
        （2026-11-07 用户问「180 到 900 秒之间呢」时查出来的）。
    - 连续的小行，相邻间隔 ≤ gap_sec，聚成一个时段
    - 时段跨度不超过 max_span_sec，超了就断开（免得一天糊成一条大杂烩）
    - 时段里只有一个程序 → 不合并（同程序的活儿上一级已经干完了）
    - 时段里 ≥ 2 个程序 → 合成一条，时长是**各段相加**（口径和上一级一致，
      不拿跨度冒充时长），起止取最早开始到最晚结束

    focus_sec 设 0 = 关掉这一步。
    """
    if focus_sec <= 0 or len(rows) < 2:
        return rows

    out = []
    cur = []
    covered = None       # 已经吐出去的行，最晚覆盖到哪个时刻（见 flush 里的说明）

    def flush():
        nonlocal cur, covered
        if not cur:
            return
        ep = None
        if len(cur) == 1 or len({r.get("app") or r.get("exe") for r in cur}) < 2:
            # 就一条 / 只有一个程序：原样输出（没什么可概括的）。
            # ★ 但「原样」只指样子，**时间还是要按 covered 切一刀**：
            #   上一级拼出来的行可能跨全程，排在它后面的一条开始得更早，
            #   那段时间前面已经算过了，再整段吐出去就是重复记账。
            #   2026-11-01 实测 10-31 因此多出 134 秒（之前修过一次 54 秒，
            #   当时只堵了三程序那一支，这两支漏在外面）。
            for r in cur:
                kept = _clip_after(r, covered)
                if kept:
                    out.append(kept)
        else:
            ep = _make_episode(cur, covered)
            if ep:
                out.append(ep)
            # ★ 返回 None = 这一组的每一段都落在前一组已经算过的时间里，
            #   整组丢掉。时间已经记过一次了，再留一条就是凭空多算
            #   （2026-10-31 实测多出 54 秒，就是这里漏的）。
        # 记下这一组**真实覆盖**到哪一刻。
        # ★ 2026-11-08 改：只有**时段行**（「边A边B」）才算"这段时间被我盖住了"。
        #   原来任何一组都算，于是上一级拼出来的长行（21:05–00:42 玩单机游戏，
        #   其中 20 分钟在 视频网站）把整条区间都标成"已覆盖"，后面那些**真实存在**
        #   的 视频网站小段一进来就被 _clip_after 裁成空、整条丢掉 —— 那 5 分钟
        #   从表格上凭空消失。而那条长行的 sec 是各段相加，它并没有真的算过
        #   那 5 分钟，所以不该拦住别人。
        #   时段行不同：它自称"这段时间就在这几个程序之间打转"，盖住整条是对的。
        if ep is not None and ep.get("episode") and ep.get("_b"):
            end = ep["_b"][1]
            if covered is None or end > covered:
                covered = end
        cur = []

    for r in rows:
        if not r.get("_b"):
            flush()
            out.append(r)
            continue
        if cur:
            # ★★ 组里已经有"墙"（≥ focus_sec）→ 它必须自己站着，不再收人。
            #   2026-11-07 修：原来只判断**新来的这一条**够不够长，于是
            #   ① 长行排在第一位时那句话根本没被执行（组里还空着）；
            #   ② 长行进组之后，后面的短行照样能不打招呼地钻进来。
            #   实测两种都翻车：20 分钟专注 + 后面 4 分钟切走 = 一条
            #   「边用WorkBuddy边看视频」，那 20 分钟被淹掉了 ——
            #   而"别让重点被淹掉"正是这一级存在的全部理由。
            wall = any(x["sec"] >= focus_sec for x in cur)
            if r["_b"][0] < cur[-1]["_b"][1]:
                # 重叠 = 上一级把两边各自拼成了跨全程的长行 = 你在两者之间来回切。
                # ★ 2026-11-08 补两道闸：原来这里无条件并进来，于是
                #   「21:05–00:42 玩单机游戏」（中间那 20 分钟在 视频网站）把每一段 视频网站
                #   都吸进来，整晚变成「边玩单机游戏边看视频 3 小时 37 分」——
                #   3.5 小时的重点被几分钟的插曲淹掉，正是这一级最不该出的错。
                #   ① 墙 + 一小段（短于 focus_sec）→ 墙不接人。那几段留给
                #      absorb_small 归位（它并进去只加秒数，不改起止）。
                #   ② 两条都够长，但拼出来超过跨度上限 → 也别硬拼。
                span = (max(r["_b"][1], cur[-1]["_b"][1]) - cur[0]["_b"][0]).total_seconds()
                if (wall and r["sec"] < focus_sec) or span > max_span_sec:
                    flush()
                else:
                    cur.append(r)
                    continue
            else:
                gap = max(0.0, (r["_b"][0] - cur[-1]["_b"][1]).total_seconds())
                span = (r["_b"][1] - cur[0]["_b"][0]).total_seconds()
                if wall or r["sec"] >= focus_sec or gap > gap_sec or span > max_span_sec:
                    flush()
        cur.append(r)
    flush()

    out.sort(key=lambda it: it["_b"][0] if it.get("_b") else datetime.min)
    return out


# 「边A边B」读得通的前提是 A、B 都是**动作**：边看视频边用WorkBuddy。
# 程序名是名词的时候就断句了 —— 「边用Edge上网边豆包」，用户 2026-11-01
# 截图里那条读着别扭。所以先看名字开头的字是不是动词，不是就换说法。
ACTION_HEADS = tuple("看刷用玩写听回问查逛聊学做改读搜买拍剪画拼跑测调录发传下开填")


def _verb_like(name: str) -> bool:
    """这个名字是不是一个「动作短语」（看视频 / 刷短视频 / 玩单机游戏）。"""
    return bool(name) and name[0] in ACTION_HEADS


# 「看视频」+「某个视频」拼成「在视频网站看某个视频」——
# 这是这一轮「像日记、别太单调」的主要来源：名词堆在后面像个标签，
# 动词提到前面才是一句话。
# ★ 只认 X 至少两个字的**专名**。「看番」「听歌」这种 X 是单字泛称，
#   硬套成「在番看」就是病句 —— 认不出来就原样返回，宁可平，不能错。
IN_PLACE_VERBS = "看刷听读逛搜查"

# 「在{哪}就干什么」的那些地方。★ 这道白名单是必须的：
# 「查资料」也是「动词 + 两个字的宾语」，套成「在资料查」就成了病句。
# 只有认得出是平台/专名的才敢把动词提前；认不出的原样保留。
KNOWN_PLACES = (
    "短视频", "快手", "视频网站", "b站", "微博", "知乎", "小红书", "豆瓣", "贴吧",
    "淘宝", "京东", "闲鱼", "网易云", "QQ音乐", "酷狗", "爱奇艺", "优酷",
    "腾讯视频", "微信读书", "起点", "Bilibili", "videoa",
    "YouTube", "Twitter", "Instagram", "TikTok", "Twitch", "Netflix",
)


def as_phrase(app: str) -> str:
    """把「看视频」改写成「在视频网站看」；改不成返回空字符串（调用方保留原样）。"""
    a = app or ""
    if len(a) < 3 or a[0] not in IN_PLACE_VERBS:
        return ""
    rest = a[1:]
    if any(ch.isspace() for ch in rest):     # 「J 肉鸽游戏」这种带空格的不动
        return ""
    # 认得出是专名才改：要么在平台表里，要么名字里带英文/数字
    # （视频网站 / Edge / GitHub —— 中文泛称「资料」「歌」「番」不会带这些）
    known = any(rest == p or rest.startswith(p) for p in KNOWN_PLACES)
    latin = any(ch.isascii() and ch.isalnum() for ch in rest)
    if not (known or latin):
        return ""
    return f"在{rest}{a[0]}"


# ---------- 把几条内容收成一句话（时段行专用） ----------
#
# 2026-11-01 傍晚用户第五轮，原话：
#   「多程序行还是清单味。『看视频、用Edge上网，ChatGPT』—— 三个词并排。
#    要再往日记靠，得把内容归到具体那个程序上再倒装，
#    写成『在Edge上看ChatGPT，顺手开着视频网站』。」
#
# 三件事，顺序不能反：
#   ① 内容归到**具体那个程序**（by_app，见 _make_episode）；
#   ② 倒装：在{地方}上{动作}{内容}；
#   ③ 其余程序不许再用顿号并排，改成「顺手开着X」。
#
# ★ 全程一条硬规矩：**认不出来就退回旧的写法，绝不硬拼**。
#   「在资料查」「在豆包上时间日记」这种病句，比清单难看得多。

# 「用Edge上网」这类工具名，尾巴上那个动作在倒装时要摘掉：
# 留着就成了「在Edge上网看ChatGPT」。只摘这几个常见尾巴，不做通用猜测。
TOOL_TAILS = ("上网", "浏览", "冲浪", "办公", "聊天", "写作", "游戏", "开会")

# 内容该配哪个动词。默认「看」—— 详情九成是网页标题、视频标题、图片站名，
# 「在看着什么」是最不容易说错的那个。少数明显不是「看」的程序在这里点名。
ATTACH_VERB = (
    ("workbuddy", "弄"),
    ("word", "写"),
    ("excel", "写"),
    ("snipaste", "截"),
    ("微信", "聊"),
    ("qq", "聊"),
    ("豆包", "问"),
)

# 一眼能看出「这不是在看东西，是在让它干活」的开头。
# 12:22 那条内容就是「参考我给你的图片，生成9张图…」—— 它是个指令，
# 「在Edge上看参考我给你的图片…」是病句。碰到这种就不拼，退回旧写法。
DO_HEADS = ("生成", "参考", "帮忙", "帮我", "让它", "写一", "做一", "画一")


def bare_name(app: str) -> str:
    """程序名 → 「那片地方 / 那个工具」：看视频→视频网站，用Edge上网→Edge。

    认不出来返回空字符串 —— 调用方就不做倒装，宁可平，不能错。
    判据和 as_phrase 共用一道白名单：`看番` 剥出来是个「番」，
    既不是地名也不是工具名，套进句子里就是病句。
    """
    a = (app or "").strip()
    if len(a) < 2:
        return ""
    if a[0] in IN_PLACE_VERBS:
        rest = a[1:]
        known = any(rest == p or rest.startswith(p) for p in KNOWN_PLACES)
        latin = any(ch.isascii() and ch.isalnum() for ch in rest)
        return rest if (known or latin) else ""
    if a[0] == "用":
        tool = a[1:]
        for t in TOOL_TAILS:
            if tool.endswith(t) and len(tool) > len(t):
                tool = tool[: -len(t)]
                break
        return tool
    return ""


def _content_verb(app: str, content: str) -> str:
    """内容该配哪个动词。返回空字符串 = 这一条配不出来，别拼。"""
    head = (content or "")[:6]
    if any(head.startswith(w) for w in DO_HEADS):
        return ""
    low = (app or "").lower()
    for key, verb in ATTACH_VERB:
        if key in low:
            return verb
    return "看"


def with_content(app: str, content: str) -> str:
    """把内容挂到**它自己的**那个程序上，说成一件事。

    「在视频网站看《燕云》」「在Edge上看ChatGPT」。做不成返回空字符串。
    """
    if not content:
        return ""
    verb = _content_verb(app, content)
    if not verb:
        return ""
    p = as_phrase(app)                    # 看视频 → 在视频网站看
    if p:
        return p + content
    place = bare_name(app)
    if not place:                          # 「豆包」这类：没动词也没「用」，认白名单
        low = (app or "").lower()
        for key, _v in ATTACH_VERB:
            if key in low:
                place = (app or "").strip()
                break
    if place:
        return f"在{place}上{verb}{content}"
    return ""


def side_clause(app: str) -> str:
    """次要程序怎么收尾：「顺手开着Edge」/「顺手开着豆包」/「同时还看番」。

    为什么不是顿号：顿号是"并列"，等于说这两件事一样重。可打开这一行的人
    心里清楚有主次 —— 主角已经在前半句里了，剩下的只交代一句"顺手开着"。
    """
    a = (app or "").strip()
    if not a:
        return ""
    bare = bare_name(a)
    if bare and bare != a:                # 看视频 → 顺手开着视频网站
        return f"顺手开着{bare}"
    if _verb_like(a):                     # 看番 / 玩肉鸽游戏：名字本身就是动作
        return f"同时还{a}"
    return f"顺手开着{a}"                  # 豆包 / Snipaste


def episode_sentence(parts, dmap, details):
    """时段行那一句人话：(前半句, 后半句, 连接符)；拼不出来返回 None。

    两种句式，按「内容出处的那个程序」占多少时间决定谁当主语：

      · 它跟主程序差不多长（≥ 一半）→ 它当主语
            「在Edge上看ChatGPT，顺手开着视频网站」
      · 它只是个边角料（几分钟）→ 主程序当主语，内容退到后半句
            「刷短视频，顺带在Edge上看时间日记」

    ★ 第二条是实测出来的：10-31 15:02 那行短视频 28 分钟、Edge 44 秒，
      第一版让 Edge 当了主语，写成「在Edge上看时间日记，顺手开着短视频」——
      读的人会以为那半小时在 Edge 上。内容归属准了，主语也得看时长。
    """
    items = [p for p in parts or [] if p.get("app")]
    if not items:
        return None
    ranked = [p["app"] for p in items]
    sec = {p["app"]: p.get("sec") or 0 for p in items}
    owner = ""
    for k in ranked:
        if any(d for d in (dmap or {}).get(k) or []):
            owner = k
            break
    if not owner:
        return None
    content = ((dmap or {}).get(owner) or [""])[0]
    said = with_content(owner, content)      # 「在Edge上看ChatGPT」
    if not said:
        return None

    main = ranked[0]
    if owner == main or sec.get(owner, 0) * 2 >= sec.get(main, 0):
        head = said
        others = [k for k in ranked if k != owner]
        return (head, side_clause(others[0]), _join(head)) if others else (head, "", "")
    # 内容在边角料里：主程序当主语，内容用「顺带」挂在后面
    return main, "顺带" + said, _join(main)


# 前半句已经用标点收过尾了，就别再补一个逗号 ——
# 「在视频网站看大模型推理引擎vLLM 是什么？，同时还看番」中间那个「？，」很难看。
SENT_END = "？?！!。.…～~；;"


def _join(head: str) -> str:
    return "" if head and head[-1] in SENT_END else "，"


def _clip_after(r, since):
    """把一行的时间裁到 since 之后。整段都在 since 之前 → None（整行作废）。

    和 _make_episode 里的裁剪同一个口径：已经被前面那条算过的时间，
    不能再算一次。时长用**减法**而不是重算区间长度 —— `merge_fragments`
    拼出来的行内部可能有空档，区间长度大于真实使用时长。
    """
    if since is None or not r.get("_b"):
        return r
    b0, b1 = r["_b"]
    if b1 <= since:
        return None
    if b0 >= since:
        return r
    r2 = dict(r)
    r2["_b"] = (since, b1)
    r2["start"] = since.strftime("%H:%M")
    r2["sec"] = max(0, r["sec"] - int((since - b0).total_seconds()))
    return r2


def _sids_of(items):
    """一串行盖住的全部原始 sid（去重，保持先后顺序）。

    这是「这一行代表哪几条真实记录」的唯一口径：合并、聚合、再合并，
    每一级都把自己的 sids 传上去。用户按 ✕ 删掉一行、或者改一行的时间，
    改的就是这一串（见 _apply_edits）—— 只认行首那一个 sid 的话，
    一条盖着十几条记录的时段行会"删不干净"。
    """
    out = []
    for r in items:
        for sid in r.get("sids") or ([r["sid"]] if r.get("sid") else []):
            if sid not in out:
                out.append(sid)
    return out


def _short(text, n=12):
    """总结区那一行是「A 2小时 · B 1小时」排下来的，名字太长会把它挤成两行。
    只用在**分项的名字**上（手记那句话），表格里的正文仍是完整的。"""
    t = str(text or "").strip()
    return t if len(t) <= n else t[:n - 1] + "…"


def _display_text(it):
    """这一行现在显示的那句话 —— 和前端 autoText() 是同一条规则：
    他改过就是他那句，没改过就是"程序 + 具体内容"拼出来的那句。

    合并要把两句话接起来，就得先算得出各自这一句。
    """
    note = it.get("note")
    if note:
        return note
    app = it.get("app") or ""
    det = it.get("detail") or ""
    if not det:
        return app
    return app + (it.get("joiner") or "") + det


def _join_groups(rows_list, ed):
    """把用户拖在一起的那几行归成一组，返回 [(组首 key, [行, ...]), ...]。

    `data/edits/<日期>.json` 里多一种记录：`{"<被拖走的那条>": {"join": "<落到的那条>"}}`。
    它不是"删掉一条再造一条"，只是**声明这两行是同一行** —— 所以撤销只要把
    这句话去掉，两条原样回来，谁的历史都没动（和 notes、del 同一个口径）。

    ★ 为什么要并查集而不是"两两配对"：合并可以叠。A 拖到 B 上，再把这个合并
      结果拖到 C 上，链就变成 A→B→C。按配对处理会出现"A 和 B 一组、B 和 C 一组"
      的重叠分组，一行被算进两遍。并查集只认"最终落到哪一条"。

    ★ 只把**两个不同的根**连起来，所以永远不会成环（文件是可以手改的）。
    """
    parent = {}

    def find(k):
        while parent.get(k, k) != k:
            parent[k] = parent.get(parent[k], parent[k])   # 路径压缩，链长了也不慢
            k = parent[k]
        return k

    keys = {it.get("key") for it in rows_list if it.get("key")}
    for k in keys:
        j = (ed.get(k) or {}).get("join")
        if j and j != k and j in keys:
            a, b = find(k), find(j)
            if a != b:
                parent[a] = b        # 让"被拖走的那条"指向"落到的那条"

    out = {}
    for it in rows_list:
        k = it.get("key")
        out.setdefault(find(k) if k else id(it), []).append(it)
    return list(out.items())


def _merge_rows(grp, root_key, date):
    """把一组行收成一行：**最早的开始 + 最晚的结束**。

    用户的原话：「用这两个中最早的开始时间和最晚的结束标签，内容区也一并合并」。
    所以：
      · 开始 = 组里最早的；结束 = 组里最晚的；跨度 = 结束 − 开始。
        ★ 不是"各段相加"。elmar（同类工具，README 里也写着 drag to merge）用的就是
          相加，但那是"这条记了多久"的口径；这里既然写成了一条，中间的空档也就
          归它了 —— 表格上写 21 分、合计只加 15 分才是真正让人发毛的那种。
      · 只要组里有一条还在进行中，合并后也还是"进行中"（它还在长）。
      · 正文不在这儿拼：合并的那一刻，前端把两句话拼好、由接口写成这一行的
        一句话（见 do_POST 的 merge 分支）。这样它就只是一条记录，
        不会每次渲染都重新拼一遍（拼法一变，旧记录的字就跟着变）。

    返回这一行本身（就地改，不新造一个 dict：原来的 details / app 都还用它）。
    """
    root = next((r for r in grp if r.get("key") == root_key), grp[0])
    # ★ 2026-11-07：起止改成拿 **datetime** 比，不再比 "HH:MM" 字符串。
    #   一天从 08:00 算起之后，跨午夜的行是合法的（22:00 → 00:38），
    #   字符串比大小会认为 00:38 比 19:47 早 —— 用户 11-04 那次合并把
    #   4 小时并成 1 分钟，就是这么来的（老代码靠"先按天劈开"绕过去的，
    #   现在不劈了，绕不过去了，只能真比时间）。
    spans = [r["_b"] for r in grp if r.get("_b")]
    ongoing = any(not r.get("end") for r in grp)
    if spans:
        t0 = min(x[0] for x in spans)
        t1 = max(x[1] for x in spans)
        start = t0.strftime("%H:%M")
        end = None if ongoing else t1.strftime("%H:%M")
        cross = (not ongoing) and t1.date() != t0.date()
        span_sec = int((t1 - t0).total_seconds())
    else:
        # 一个带 _b 的都没有（正常走不到：手记也有 _b 了）—— 退回按钟点算
        start = min((r.get("start") or "" for r in grp))
        ends = [r["end"] for r in grp if r.get("end")]
        end = None if ongoing else (max(ends) if ends else None)
        cross = bool(end and end < start)
        b = edits.as_datetimes(date, start, end or datetime.now().strftime("%H:%M")) \
            if start else None
        if b and b[1] < b[0]:
            b = (b[0], b[1] + timedelta(days=1))
        span_sec = int((b[1] - b[0]).total_seconds()) if b else 0
        t0, t1 = b if b else (None, None)

    sids = []
    for r in grp:
        for s in (r.get("sids") or []):
            if s not in sids:
                sids.append(s)

    root["start"] = start
    root["end"] = end
    root["ongoing"] = ongoing
    root["sids"] = sids
    root["merged"] = len(grp)          # 只作标记：这一行是几条并出来的
    root["next"] = cross
    root["sec"] = span_sec
    # ★ 合并出来的这一行也有自己的真实区间（2026-11-07）：算账、判"跨没跨午夜"
    #   都要用它。留成"根原来那一段"会小一圈 —— 它可能只是组里最晚开始的那段。
    root["_b"] = (t0, t1) if t0 and t1 else None
    # ★ 2026-11-15：段也要合起来。合并出来的这条仍然由**原来那几段**构成，
    #   不是"最早的开始到最晚的结束"一整条 —— 表格上画刻度条要的是真段落。
    segs = []
    for r in grp:
        for x in (r.get("_segs") or ([r["_b"]] if r.get("_b") else [])):
            if x not in segs:
                segs.append(tuple(x))
    root["_segs"] = sorted(segs)

    # 正文：把组里各自"现在显示的那句"接起来（同一句不重复接）。
    # ★ 根上如果已经有 note（他之前手动改过那句），note 优先 —— 那句已经
    #   包含了要显示的全部内容，再拼一遍就成了「A；B；A；B」。
    if not root.get("note"):
        text = ""
        for r in sorted(grp, key=lambda x: x.get("start") or ""):
            text = _join_two(text, _display_text(r))
        if text:
            root["app"] = text
            root["detail"] = ""
            root["joiner"] = ""
    return root


def _segs(text):
    """把一句话切成 [(前面那个标点, 这一小句), ...]，第一小句的标点记成 ""。

    ★ 切分只为比对，**拼回去要用原标点** —— 一律换成「；」的话，
      「在视频网站看视频，顺手开着WorkBuddy」会变成两句并列的话，而那本来是
      「同一段时间的两半」（主活动 + 顺带在干什么），逗号才是对的。
    """
    raw = (text or "").strip()
    if not raw:
        return []
    parts = _SEG_RE.split(raw)          # 交替：文本, 标点, 文本, 标点 …
    out = []
    for i in range(0, len(parts), 2):
        seg = parts[i].strip()
        if not seg:
            continue                    # 「A，，B」中间那个空段
        out.append(("" if i == 0 else (parts[i - 1] or "；"), seg))
    return out


def _absorb(segs, sep, seg):
    """把一小句并进已有的 [(标点, 小句), ...]，重复的不要。

      · 和前面某句一模一样            → 不要
      · 被前面某句**包含**            → 不要（前面那句信息更全）
      · **包含**前面某句              → 顶掉它（换成信息更全的这句）
      · 都不是                        → 接上去，用它自己带来的标点

    ★ 三条判据都**不设长度门槛**：短的那句天然被长的吸收，这才是对的。
      我第一版给「包含」加了「两字以上」的限制，结果「玩」和「玩单机游戏」
      并排留在了一行里 —— 真正该防的是短句**吞掉**长句，而那个方向
      本来就轮不到它：短的永远是被顶掉 / 被丢掉的那一方。
    """
    for i, (_s, p) in enumerate(segs):
        if seg == p:
            return
        if seg in p:
            return
        if p in seg:
            segs[i] = (_s, seg)
            return
    segs.append((sep or "；", seg))


def _join_two(one, two):
    """两句话接起来，**重复的小句只留一次**。★ 必须和前端 app.js 的 joinTwo() 一模一样。

    2026-11-04 用户截图：6 条并成一条之后成了
      「边看视频边用WorkBuddy；用WorkBuddy，顺带在Edge上看时间日记；
        在视频网站看桌面端直播间，顺手开着WorkBuddy；在视频网站看互联网架构就这？…，
        顺手开着WorkBuddy；在Edge上看时间日记，顺手开着WorkBuddy」
    「用WorkBuddy」「顺手开着WorkBuddy」几乎每一句尾巴上都复读一遍。

    ★ 老版本只比**整句**（相等 / 互相包含），可这几条都是「整句不相等、
      里面某半句重复」，所以一条都拦不住 —— 越是同一件事拖成好几条，
      越必然踩这个坑。现在落到小句上比（见 _absorb）。

    整句的包含关系仍然先判一次：反方向时按小句比会多留一句出来
    （「在视频网站看三国杀」+「玩肉鸽游戏，顺带在视频网站看三国杀」）。
    """
    one = (one or "").strip()
    two = (two or "").strip()
    if not one:
        return two
    if not two or one == two:
        return one
    if two in one:
        return one
    if one in two:
        return two

    segs = _segs(one)
    for sep, seg in _segs(two):
        _absorb(segs, sep, seg)
    return _join_segs(segs)


def _join_segs(segs):
    """把 [(标点, 小句), ...] 拼回一句话。第一句前面不带标点。"""
    out = ""
    for i, (sep, seg) in enumerate(segs):
        out = seg if i == 0 else out + (sep or "；") + seg
    return out


def _account(rows, ed, date, span_of, app_of, dropped=None):
    """把用户改动套上去，并重算「今天一共记了多久」和「主要花在哪」。

    ed 是这一天的改动表（`data/edits/<日期>.json`，见 ui/edits.py）：
    `{"<行 key>": {"del": 1}}` 删掉，`{"<行 key>": {"s": "00:03", "e": "00:12"}}` 改时间，
    `{"<行 key>": {"add": 1, "s": ..., "e": ..., "text": ...}}` 是用户凭空补的一条。

    ★ 为什么合计不能继续用「原始各段并集」：
      删掉一行，那段时间就不该再出现在今天里；改过时间的行，表格上写着 9 分，
      合计还按原始的 1 分算 —— 两处对不上，用户会以为改动没生效。
      所以账跟着表格走：**改过的行用新区间顶替它的原始段，删掉的行整段不算**。

    返回 (保留下来的行, 合计秒数, 分程序列表)。
    """
    # 一、用户凭空补的那几条：账本里没有它们，所以不在 rows 里，得先长出来。
    #    它们和"改过时间的一行"是同一种东西 —— 一个用户认下的区间 + 一句话。
    #    ★ 先长出来再分组：手记也能被拖到别的记录上合并（前端不排斥它）。
    manual = []
    for k, e in ed.items():
        if not e.get("add"):
            continue
        s, t = e.get("s"), e.get("e")
        if not (s and t and edits.span_ok(s, t)):
            continue                      # 文件可以手改，改坏了就当没这条
        text = edits.clean_text(e.get("text")) or "手记"
        manual.append({
            "start": s, "end": t,
            "sec": (edits.to_min(t) - edits.to_min(s)) * 60,
            # 手记没有程序名，只有一句话 —— 直接把它放在内容区那个位置上，
            # 前端照常渲染（autoText 拼出来就是这一句，不多不少）
            "app": text, "exe": "", "title": "",
            "details": [], "detail": "", "more": 0, "joiner": "",
            "ongoing": False, "manual": True, "key": k,
            # ★ 手记也要有 _b（2026-11-07）：合并时"谁最早、谁最晚"要拿它比。
            #   没有它，手记被拖到真实记录上时自己的那段就被丢掉 ——
            #   用户 11-04 就是先补了「21:45–24:00 玩单机游戏」，再把它拖到
            #   真实那条上，结果真实记录 21:45→次日 00:38 被裁成到 24:00 为止。
            "_b": edits.as_datetimes(date, s, t),
        })

    # 二、按「拖动合并」分组。没合过的每组就一行，行为和以前完全一样。
    #    ★ 2026-11-15：dropped 是「累计不够门槛、被 merge_by_app 丢掉」的那几段。
    #      它们不在 rows 里，但 span_of 里还留着，不先扣掉合计就会比表格大。
    drop = set(dropped or ())   # 被删掉的那些原始记录（整段不算）
    resized = []            # [(起, 止, 记账用的名字, 这一组盖住的 sid)]
    kept = []
    for root_key, grp in _join_groups(rows + manual, ed):
        # 组里任何一条被删过 → 整组都不要。正常操作下降不到这儿
        # （删掉的行走不到屏幕上，也就拖不动），但文件是可以手改的。
        if any((ed.get(it.get("key") or "") or {}).get("del") for it in grp):
            for it in grp:
                drop.update(it.get("sids") or [])
            continue

        # 各自先套上自己的时间改动（span_ok 再判一次：文件可以手改，
        # 改坏了就当没改，别让一行怪数毁掉整页）
        for it in grp:
            e = ed.get(it.get("key") or "") or {}
            s, t = e.get("s"), e.get("e")
            if s and t and edits.span_ok(s, t):
                it["start"], it["end"] = s, t
                it["sec"] = (edits.to_min(t) - edits.to_min(s)) * 60
                it["ongoing"] = False
                # ★ _b 要跟着改（2026-11-07），后面合并是拿 _b 比早晚的，
                #   只改 start/end 不改 _b，被改过时间的这一条会拿**原始**区间
                #   去参与比较，合并结果又变回改之前的样子。
                it["_b"] = edits.as_datetimes(date, s, t)
                # 时间被他改成了一整段，刻度条也就只有这一段（2026-11-15）
                it["_segs"] = [tuple(it["_b"])] if it["_b"] else []

        # ★ 合并会把正文换成"两句接起来"，那是个句子、不是程序名。
        #   分项那一行要的是程序名，所以先在合并之前抓住它。
        base = next((r for r in grp if r.get("key") == root_key), grp[0])
        base_name = base.get("app") or base.get("exe") or "（未知）"
        if len(grp) > 1:
            it = _merge_rows(grp, root_key, date)
        else:
            it = grp[0]

        # 组首自己名下的时间改动：以它为准。
        # ★ 合并出来的行更是如此 —— 用户改的是**屏幕上那一条**，
        #   不能让被并进来的哪条把它拽回去。
        # ★★ 但手记的 s/e 不能当"改动"（2026-11-07）：一条手记的 s/e 在文件里
        #   同时兼着两个身份 —— «它自己那段区间» 和 «他后来改的时间»。分不开，
        #   就拿 `t` 标记认：「他真在表格上改过这一行的时间」时 op=time 会写 t。
        #   不认这个标记的话，11-04 那条手记「21:45–24:00」被拖到真实记录上，
        #   会把真实记录一直玩到次日 00:38 的尾巴一起裁掉 —— 正是用户说的
        #   「22 点到 24 点没记录」。
        e = ed.get(it.get("key") or "") or {}
        s, t = e.get("s"), e.get("e")
        edited = bool(s and t and edits.span_ok(s, t)) and (
            not e.get("add") or bool(e.get("t")))
        if edited:
            it["start"], it["end"] = s, t
            it["sec"] = (edits.to_min(t) - edits.to_min(s)) * 60
            it["ongoing"] = False
            it["_b"] = edits.as_datetimes(date, s, t)   # 账也按他改的算
            it["_segs"] = [tuple(it["_b"])] if it["_b"] else []

        kept.append(it)

        # 记账口径：账跟着表格走。
        #   · 合过的、改过时间的 → 整段顶替原来的各个分项
        #   · 手记（没有原始记录）→ 只能整段算
        #   · 其余的行 → 照旧，仍然由 span_of 里那几段并集去算
        sids = it.get("sids") or []
        if len(grp) > 1:
            # 并到哪条，这段时间就算谁的（和「内容归到谁」同一个口径）
            name = _short(base_name)
        elif sids:
            # 单行、只是被改过时间：仍然记在它原来那个程序头上
            name = app_of.get(sids[0], "（未知）")
        else:
            # 手记：名字用那句话本身
            name = _short(it.get("app") or "（未知）")
        if len(grp) > 1 or edited or not sids:
            if it.get("start"):
                # ★ 记的是**区间**（datetime 对），不是两个 "HH:MM" 字符串
                #   （2026-11-07）。跨午夜的行（19:46 → 次日 00:38）按钟点
                #   拼回去会被当成"同一天 00:38"，减出负数 —— 那次合计从
                #   12.5 小时掉到 10.25 小时就是这么来的。
                bb = it.get("_b")
                if not bb:
                    bb = edits.as_datetimes(
                        date, it["start"],
                        it.get("end") or datetime.now().strftime("%H:%M"))
                resized.append((bb, name, sids))

    # 改过时间/合过的行可能整个挪了位置（00:03 改成 23:30），顺序要跟着重排；
    # 补的那几条也一起排 —— 用户要的就是"按开始时间归到该在的位置"
    # ★ 2026-11-08：按 **datetime** 排，不再按 "HH:MM" 字符串。
    #   一天从 08:00 算起之后，凌晨 01:03 那条属于**这一天**（它是昨晚玩到一点
    #   接着又开的那一段）。按字符串排，"01:03" < "08:00"，它会跑到表格最上面 ——
    #   实测 11-07 那一页顶上就多出一条「01:03 现在 games」。
    #   顺带：下面 absorb_small 是按顺序前后找邻居的，顺序一乱，碎片就归错地方。
    #   _b 缺了（只有手搓的测试行才可能）就退回拿 start 拼一个，别让它们全挤到最后。
    def _order(r):
        b = r.get("_b")
        if b:
            return b[0]
        try:
            return datetime.fromisoformat(f"{date}T{r['start']}")
        except (KeyError, TypeError, ValueError):
            return datetime.max

    # ★ 2026-11-15：一行由哪几段拼成 —— 页面拿它画刻度条（见 build_day 末尾）。
    #   合并出来的行沿途带着 _segs；手记、只有一段的行没有，就按它自己那一段算。
    for it in kept:
        if not it.get("_segs"):
            it["_segs"] = [tuple(it["_b"])] if it.get("_b") else []

    kept.sort(key=_order)

    resized_sids = set()
    for _bb, _name, sids in resized:
        resized_sids.update(sids)

    acct = {}
    for sid, b in span_of.items():
        if sid in drop or sid in resized_sids:
            continue
        acct.setdefault(app_of.get(sid, "（未知）"), []).append(b)
    for bb, name, _sids in resized:
        acct.setdefault(name, []).append(bb)

    total = merge_span([b for v in acct.values() for b in v])
    # ★ 手记在分项里也标一下（2026-11-08，搜索页要画方块图才发现）：
    #   手记的 app 名就是**用户写的那句话**，跟程序名混在同一个列表里。
    #   日页面上看不出问题（左边是句子、右边是时长，一眼就知道不是程序），
    #   但方块图上一块「11点起床，之后去食堂…」和一块「玩肉鸽游戏」长得一模一样，
    #   还撞成同一个绿 —— 一块是程序、一块是一句话，不该分不清。
    #   这里只加一个标记，怎么用它由前端决定（现在是画成中性灰）。
    #   ★ 名字要过一遍 _short：分项里的手记名是截过的（"11点起床，之后去食…"），
    #     拿原文去比会一个都对不上 —— 第一版就是这么写的，实测全是 False。
    manual_names = {_short(m["app"]) for m in manual}
    groups = sorted(({"app": k, "sec": merge_span(v),
                      "manual": k in manual_names} for k, v in acct.items()),
                    key=lambda g: -g["sec"])
    return kept, total, groups


def _make_episode(items, since=None):
    """把一串小行合成一条时段，并给它起一句话。

    since：前一条已经算到哪一刻。落在它之前的段要裁掉 —— 那些时间已经记在
    前一条名下了。不裁的话，两组的区间会重叠，同一段时间被算两次，
    于是出现"各行时长加起来比原始记录还多"这种不可能的事。
    裁完一段不剩（整组都在 since 之前）就返回 None，让调用方丢掉这组。
    """
    bounds = {}                      # 程序 -> [区间]
    for r in items:
        b = r["_b"]
        if since is not None:
            if b[1] <= since:
                continue             # 整段都在前一条里
            if b[0] < since:
                b = (since, b[1])    # 只取没算过的那一截
        k = r.get("app") or r.get("exe") or "（未知）"
        bounds.setdefault(k, []).append(b)
    if not bounds:
        return None

    if len(bounds) < 2:
        # ★ 裁完只剩一个程序：这已经不是"在几个程序之间来回"了，硬编一个
        #   「边A边A」会崩（ranked[1] 不存在），也别丢时间 —— 按普通行吐出去，
        #   名字就用那个程序名。这一支只有"本组大部分时间已被前一条算过"时
        #   才会走到。
        k = next(iter(bounds))
        b0 = min(b[0] for b in bounds[k])
        b1 = max(b[1] for b in bounds[k])
        return {
            "start": b0.strftime("%H:%M"),
            "end": None if items[-1]["ongoing"] else b1.strftime("%H:%M"),
            "app": k,
            "exe": items[-1].get("exe", ""),
            "title": items[-1].get("title", ""),
            "ongoing": items[-1]["ongoing"],
            "sec": merge_span(bounds[k]),
            "sids": _sids_of(items),
            "_b": (b0, b1),
        }
    sec = {k: merge_span(v) for k, v in bounds.items()}
    ranked = sorted(sec, key=lambda k: -sec[k])

    anchor = max(items, key=lambda r: r["sec"])   # 代表标题跟最长那段走
    # 时段里每个程序**各自**看过的内容，按时间顺序。
    # ★ 2026-11-01 傍晚用户第五轮：「看视频、用Edge上网，ChatGPT」三个词并排，
    #   像清单不像日记。根子在这里 —— 原来所有程序的内容都扔进一个筐（seen_d），
    #   拼句子时根本不知道「ChatGPT」是 Edge 的、不是 视频网站的。
    #   现在按程序分开存（by_app），拼句子那一层才有"这句话该挂在谁身上"。
    by_app = {}
    for k in ranked:
        by_app[k] = []
        for r in items:
            if (r.get("app") or r.get("exe") or "（未知）") != k:
                continue
            for d in r.get("details") or []:
                if d not in by_app[k]:
                    by_app[k].append(d)
    # seen_d 仍然要拼（悬停里列全部内容、以及"这一行还有几条"都用它）。
    # 顺序不是"谁先说谁在前"，而是**主程序（时长最长那个）的排在前面**。
    seen_d = []
    for k in ranked:
        for d in by_app[k]:
            if d not in seen_d:
                seen_d.append(d)

    # ★ 2026-11-01 用户圈着表格里那一截说「没必要写」——
    #   原来三个以上写成「用Edge上网、豆包 等 4 个」。「等 N 个」是个计数，
    #   不是内容：看表的人关心"在干嘛"，不关心"同时开了几个窗口"
    #   （有几个程序在悬停的 parts 里，表格不是账本）。
    #   但换成「来回切」写满一整天又太吵 —— 11 月 1 号十四条里六条带着它，
    #   比原来的「等 N 个」还扎眼。所以只在**这一行没有具体内容**时才补上，
    #   用来解释"为什么两个程序并列"；一旦下面已经有内容，名字就退回去当标签。
    if len(ranked) == 2 and _verb_like(ranked[0]) and _verb_like(ranked[1]):
        name = f"边{ranked[0]}边{ranked[1]}"
    elif seen_d:
        name = f"{ranked[0]}、{ranked[1]}"
    else:
        name = f"{ranked[0]}、{ranked[1]}来回切"
    # ★ 起止要取所有段里的**最早和最晚**，不能取「第一条的开始、最后一条的结束」：
    #   上一级拼出来的行可能跨好几个小时（10-29 就有 12:15–15:36 这种），
    #   它排在中间时，最后一条的结束早于它的结束，算出来的区间会短得离谱，
    #   于是出现「12:12–13:44 却写了 3.4 小时」这种自相矛盾的行。
    # 起止用**裁剪后**的段（bounds 里那些），不能用原始的 _b：
    # 被裁过的段起点是 since，用原始值会写出"起点落进上一条区间"的怪行。
    allb = [b for v in bounds.values() for b in v]
    t0 = min(b[0] for b in allb)
    t1 = max(b[1] for b in allb)
    return {
        "start": t0.strftime("%H:%M"),
        "end": None if items[-1]["ongoing"] else t1.strftime("%H:%M"),
        "app": name,
        "exe": anchor["exe"],
        "title": anchor["title"],
        "ongoing": items[-1]["ongoing"],
        # ★ 这一条的时长用**并集**，不是各段相加。
        #   上一级（同一个程序）用相加，是因为段与段之间空着的那些时间
        #   确实在做别的事，不该算它。这一级不一样：时段被定义成
        #   「这段时间就在这几个程序之间打转」，整个区间都归它。
        #   而且老数据（10-29 并行记账）区间大量重叠，相加会把 1.5 小时
        #   放大成 6.6 小时 —— 并集只算一次，永远不会超过真实经过的时间。
        "sec": merge_span([b for v in bounds.values() for b in v]),
        "details": seen_d,
        # 程序 -> 它自己看过的内容。只在服务端用来拼那句话（拼完就丢，
        # 不发给页面）：发出去等于把一份能重构出"每个程序在干嘛"的明细
        # 挂在每一行上，而页面上根本用不到。
        "dmap": by_app,
        # 用户补充说明挂在这一行上：取时段里**最早那条**原始记录的 sid，
        # 与上一级同一个口径 —— 这一行的身份由"它从哪条记录开始"决定。
        "sid": items[0].get("sid"),
        # 这一条时段盖住了哪几条原始记录。用户在表格上按 ✕ 删掉这一行、
        # 或者把它的起止改掉，都要落到这些记录身上（见 _apply_edits）：
        # 只按 `sid` 删的话，一条时段行（可能盖着十几条记录）只会少掉
        # 第一条，剩下的重新聚起来又是一模一样的一行 —— 看着像没删掉。
        "sids": _sids_of(items),
        "_b": (t0, t1),
        "episode": True,
        # 悬停能看到「边A边B」里 A 和 B 各占多久
        "parts": [{"app": k, "sec": sec[k]} for k in ranked],
    }


def merge_same_episodes(rows, gap_sec: int):
    """相邻两条时段，**做的是同一件事**就并成一条。

    上一级按「间隔 ≤ gap」断开，于是 14:10–14:23 和 14:33–15:02 各占一行，
    两行都写着「边用WorkBuddy边刷短视频」。中间那 10 分钟你并没有停下来 ——
    对看表的人来说，这就是一件事被打断了一下，两行同名并排摆着只是重复。

    ★ 只并**时段行**（episode）。普通行一律不动：
      上午用微信、下午用微信，中间隔着三小时，硬并会造出
      「09:00 – 17:00 却只用了 20 分钟」这种自相矛盾的行。
      时段行本身已经是概括（名字不是程序名，而是一句描述），
      重复的是描述，不是时间。
    ★ 时长用**相加**，不是跨度：两段之间的空档真去干别的了，不该算给它。
      这和上一级 `merge_fragments` 的口径一致。
    """
    if len(rows) < 2:
        return rows

    def key_of(it):
        """两行「算同一件事」的判据：由哪几个程序组成。

        返回 None 表示这行不参与合并（普通行、或者结构不完整）。
        """
        if not it.get("episode") or not it.get("parts") or not it.get("_b"):
            return None
        return tuple(sorted(p["app"] for p in it["parts"]))

    out = []
    for it in rows:
        k = key_of(it)
        prev = out[-1] if out else None
        if k is None or prev is None or key_of(prev) != k:
            out.append(it)
            continue
        gap = (it["_b"][0] - prev["_b"][1]).total_seconds()
        if gap < 0 or gap > gap_sec:
            out.append(it)
            continue

        prev["end"] = it["end"]
        prev["ongoing"] = it["ongoing"]
        prev["sec"] += it["sec"]
        prev["_b"] = (prev["_b"][0], it["_b"][1])
        # 两条时段并成一条，它盖住的原始记录也要并（删除/改时间都按这一串走）
        prev["sids"] = _sids_of([prev, it])
        agg = {}
        for p in list(prev["parts"]) + list(it["parts"]):
            agg[p["app"]] = agg.get(p["app"], 0) + p["sec"]
        ranked = sorted(agg, key=lambda a: -agg[a])
        prev["parts"] = [{"app": a, "sec": agg[a]} for a in ranked]
        merged = list(prev.get("details") or [])
        for d in it.get("details") or []:
            if d not in merged:
                merged.append(d)
        prev["details"] = merged
        # 内容归属（程序 -> 它看过的内容）也要跟着并：这两行说的是同一件事
        # （parts 完全一致才并到这里），谁先记下内容就留谁的。
        dm = prev.get("dmap") or {}
        for k, v in (it.get("dmap") or {}).items():
            if not dm.get(k) and v:
                dm[k] = v
        prev["dmap"] = dm
    return out


def absorb_small(rows, absorb_sec: float, gap_sec: float):
    """把夹在长行中间的一两分钟小碎片，并进挨着它的那条。

    用户（2026-11-05）圈着表格问：「这个结束时间和下一个开始时间离得近，
    想自动合并，有地方设置中能改吗」。那两行是

        19:01 – 19:02   用Edge上网   2 分
        19:03 – 19:46   看番         43 分

    ★ 为什么前三级合并都做不到：
      · merge_fragments 只拼**同一个程序**（跨程序拼等于说"你一直在看番"）
      · group_episodes 只聚短行，而它把够长的行当"墙"—— 墙两边不会被它
        捏到一起。这条两边都是 20 分钟以上的墙，于是孤零零站着。
      · merge_same_episodes 只管时段行

    ★ 判据抄 ActivityWatch 的 flood()（aw_transform/flood.py）：它把事件
      之间的空档"灌平"—— 延伸相邻那条把空隙盖掉，空档超过 pulsetime 就不动。
      这里换个方向用：不灌空档，而是把**太短的一条**当成空档处理（它本质上
      就是"切了一下又切回来"留下的脚印）。抄的就两条：延伸相邻那条、
      超过阈值宁可不动。

    ★ 优先并进**后面**那条，不是前面：
      并进前面，前一条结束变成 19:02，与后面的 19:03 之间**还留一道缝**——
      用户抱怨的正是这道缝。并进后面（把它的开始提到 19:01），前一条结束
      19:01 与新开始 19:01 严丝合缝，缝才算真没了。
      后面没有能收留的（末尾 / 隔太远），才退回去并进前面。

    ★ 只动显示，不动账：并进去的秒数加到收留它的那一行上（「多久」列本来
      就是各段相加）；合计和分项由 _account 按原始区间另算，跟这里无关。

    不收留的几种行（原样留着）：
      · 手记（manual）—— 用户自己写的起止，不许替它改
      · 正在进行的（ongoing）—— 没有结束时间，谈不上"夹在中间"

    以下几种行不会被并掉（它们自己就是用户要看的东西）：
      · 时段行（episode）—— 它已经是一句概括，不参与当碎片
      · 手记、正在进行的、挂了用户说明的（note）—— 并进去那句话就没地方显示了

    absorb_sec 设 0 = 不并，多短都单独一行。
    """
    if absorb_sec <= 0 or gap_sec < 0 or len(rows) < 2:
        return rows

    def gap_between(end_hhmm, start_hhmm):
        # ★ to_min 给的是**分钟**，阈值是**秒** —— 乘 60。少乘这一次，
        #   300 秒的墙会被当成 300 分钟，隔 29 分钟的两行也敢并。
        return (edits.to_min(start_hhmm) - edits.to_min(end_hhmm)) * 60

    def gap_of(a, b):
        """a 的结束到 b 的开始隔了几秒。**负数 = 两条在时间上叠着**。

        ★ 2026-11-13 修：原来判据写死 `0 <= gap <= gap_sec`，把「叠着」
          当成「离得远」拒之门外。11-12 那天的实际情况：

              23:58–00:20  games（23:58 起连着三段，中间夹着两次切 视频网站）
              00:17–00:21  看视频（00:17:15 那 44 秒 + 00:20:27 那 44 秒合成
                            一条 —— 两段只隔 148 秒，不到 merge_gap_sec）

          后一条的开始（00:17）比前一条的结束（00:20）**还早**：前一条的
          span 已经把它开头那 44 秒盖在里面了，只有最后 44 秒露在门外。
          而"叠着"比"挨着"更该并 —— 它连缝都没有。旧判据算出来
          `00:17 - 00:20 = -3 分钟 = -180 秒`，`0 <= -180` 不成立，这 1.5
          分钟就孤零零留成了表格最下面一张卡。

        ★ 优先用 _b（datetime）算，不拿 "HH:MM" 相减：跨午夜的行
          （22:43–00:42）按钟点比大小会得出"00:42 比 22:43 早"。
          _b 没有的时候（零长行：起止同一秒，span_bounds 返回 None）才退回
          钟点相减，而且**要把跨午夜补回来** —— 否则 23:59 → 00:31 算出来是
          −23.5 小时，看着像"叠得死死的"，两条隔了半小时的会被并成一条
          （10-28 那天就是这么把 23:56 和 00:31 粘在一起的）。
        """
        x, y = a.get("_b"), b.get("_b")
        if x and y:
            return (y[0] - x[1]).total_seconds()
        if a.get("end") and b.get("start"):
            g = gap_between(a["end"], b["start"])
            # ★ 两个答案里取近的那个：钟点相减分不清"跨了午夜"还是"往回叠了
            #   一分钟"。23:59 → 00:31 是隔了半小时（−23.5 小时 + 一天 = 32
            #   分钟），23:58 → 23:57 是叠了 1 分钟（+ 一天 = 23.9 小时）。
            #   取绝对值小的那个，两种都对。
            g2 = g + 24 * 3600
            return g2 if abs(g2) < abs(g) else g
        return None

    def span_of(it):
        """这一条从开始到结束横跨多少秒（不是 sec —— sec 是各段相加）。"""
        b = it.get("_b")
        if b:
            return (b[1] - b[0]).total_seconds()
        return max(0.0, float(it.get("sec") or 0))

    def near_enough(g, p):
        """这条缝（g = 后一条开始 − 前一条结束）算不算「挨着」。

        ★ 负的一侧要有下界：重叠的深度不许超过 max(它自己横跨的长度, 一个
          缝的容差)。没有这道下界，一个算错方向的负值（跨午夜、零长行）会把
          相隔几小时的两条说成"叠着"。而"压在尾巴上"本来就是有界的 ——
          前一条最多盖住它的整个开头，剩下的露在外面，露出来的那截就是 g。
        ★ 为什么还要带 gap_sec 这个下限：零长行（起止同一秒）横跨长度是 0，
          只按 0 算就永远并不进去 —— 而它恰恰是最该并的一种（10-28 那天
          23:59 那几条一秒的边角）。一个"点"往回叠一个缝的容差，不算远。
        ★ g 的正负由调用方决定谁在前谁在后：settle 里 host 在前（p 压在它
          尾巴上），pend 里 host 在后（p 探进它脑袋里）。
        """
        if g is None:
            return False
        return -max(span_of(p), gap_sec) <= g <= gap_sec

    def small(it):
        # ★ 2026-11-09 改：时段行（episode）也算碎片，只要它够短。
        #   原来一律排除，理由是"它已经是一句概括"。可一条 1.1 分钟的
        #   「在Edge上看时间日记」概括了什么？用户在 11-08 那张截图里
        #   连这种一起问「全一分钟的不污染数据吗」。够短的概括没有信息价值，
        #   而它并进去时内容照样留在 details 里（悬停看得见），一句话都没丢。
        return (not it.get("manual")
                and not it.get("ongoing") and not it.get("note")
                and it.get("start") and it.get("end")
                and (it.get("sec") or 0) < absorb_sec)

    def can_take_host(dst):
        """这一行能不能收留别人。

        时段行（episode）可以收留：碎片并进去时，`parts`（悬停里「A 几十分钟
        / B 几分钟」）也跟着长，否则两个数对不上。
        ★ 原来这里写的是"碎片整段在它区间外面（gap ≥ 0 才不会重叠）"——
          2026-11-13 起不再成立：叠在它尾巴上的碎片也允许并，见 near_enough。
        """
        return not (dst.get("manual") or dst.get("ongoing"))

    def fold(dst, src, forward: bool = False, inside: bool = False):
        """src 折进 dst。

        forward = dst 是后面那条，把它的开始提前到 src 的开始。
        inside  = src 整段就在 dst 里面（见下面的 inside()）—— 起止一个都不动，
                  只把秒数和内容点上去。★ 这一种必须单独有：拿 forward=真 去折，
                  会把「21:05–00:42 玩单机游戏」的开始改成「22:30」（那条 视频网站 的开始），
                  3 小时 37 分当场缩成 1 小时 —— 和 11-04 那次把 4 小时并成
                  1 分钟是同一个错。
        """
        dst["sids"] = list(dst.get("sids") or []) + list(src.get("sids") or [])
        dst["sec"] = (dst.get("sec") or 0) + (src.get("sec") or 0)
        if inside:
            pass
        elif forward:
            dst["start"] = src["start"]
            if dst.get("_b") and src.get("_b"):
                dst["_b"] = (src["_b"][0], dst["_b"][1])
        else:
            dst["end"] = src["end"]
            if dst.get("_b") and src.get("_b"):
                dst["_b"] = (dst["_b"][0], src["_b"][1])
        merged = list(dst.get("details") or [])
        for d in src.get("details") or []:
            if d not in merged:
                merged.append(d)
        dst["details"] = merged
        if dst.get("parts"):        # 时段行的分项，要跟着长（见 can_take_host）
            name = src.get("app") or src.get("exe") or "（未知）"
            for p in dst["parts"]:
                if p.get("app") == name:
                    p["sec"] += src.get("sec") or 0
                    break
            else:
                dst["parts"].append({"app": name, "sec": src.get("sec") or 0})
                dst["parts"].sort(key=lambda p: -p["sec"])

    def inside(dst, src):
        """src 整段落在 dst 的区间**里面**（不是挨着，是被包住）。

        ★ 为什么单列一条：上面那些判断都靠「两条之间空了多少」，而这一种情况
          两条之间根本没有空 —— 上一级把同一个程序拼成了一条跨全程的长行
          （21:05–00:42 玩单机游戏），中间那几段 视频网站 是被它**包在肚子里**的。
          gap 算出来是负数或几十万秒，前后两条路都走不通，那 5 分钟就
          孤零零留在表上，或者干脆被当成"离得远"另起一行。
        ★ 用 _b（datetime）比，不用 "HH:MM"：跨午夜的行（22:43–00:42）按钟点
          比大小会得出"00:42 比 22:43 早"，包不住任何东西。
        """
        a, b = dst.get("_b"), src.get("_b")
        if not (a and b):
            return False
        return a[0] <= b[0] and b[0] < a[1] and b[1] <= a[1]

    def find_host(out, p):
        """从后往前找一条能把它整个包住的行，返回下标；找不到 -1。

        ★ 2026-11-09 修：原来只拿 out[-1]（紧挨着的上一行）去判 inside。
          用户 11-08 晚的实际情况是：

              21:41–00:40  玩塔防游戏      ← 横跨两个多小时的墙
              21:41–21:44  在Edge上看…     ← 同一分钟开始，短的排在墙**后面**
              21:54          在视频网站看 33 秒  ← 这 4 条碎片
              22:28          在视频网站看 53 秒
              22:39          在视频网站看 36 秒
              23:20          在视频网站看 34 秒

          碎片紧邻的上一行是那条 1.1 分钟的小行，包不住它，于是四条各自
          独立成行 —— 页面上四张一模一样的卡，用户问「这几个全一分钟的
          不污染数据吗」。★ 语义上「被谁包住」和"挨不挨着"没有关系：
          被包住就是被包住，墙在它前面还是后面都一样。所以从后往前扫。
        """
        for i in range(len(out) - 1, -1, -1):
            it = out[i]
            if can_take_host(it) and inside(it, p):
                return i
        return -1

    def fold_episode(dst, src):
        """把一条很短的时段行折进墙里。

        ★ 为什么不能直接调 fold：fold 是把 src 的 sec 整个加过去，可时段行的
          sec 是它自己那些段的合计，其中**可能也含墙自己那些段**（同一条原始
          记录，墙和这条概括都看得到它）。按 sec 加就是重复记账 —— 用户最恨的
          那种"数字虚高"。所以逐 part 比：墙自己的那部分跳过，别的照加。
        """
        host = dst.get("app") or ""
        add = 0
        for p in src.get("parts") or []:
            if (p.get("app") or "") == host:
                continue          # 墙已经算过这一段了
            add += p.get("sec") or 0
        dst["sec"] = (dst.get("sec") or 0) + add
        dst["sids"] = list(dst.get("sids") or []) + list(src.get("sids") or [])
        merged = list(dst.get("details") or [])
        for d in src.get("details") or []:
            if d not in merged:
                merged.append(d)
        dst["details"] = merged

    def settle(out, p):
        """给一条碎片找归宿：先找包住它的，再找挨着它的，最后只能自己站着。"""
        i = find_host(out, p)
        if i >= 0:
            dst = out[i]
            if p.get("episode") and not dst.get("episode"):
                fold_episode(dst, p)      # 概括折进墙：按 parts 加，别重复
            else:
                fold(dst, p, inside=True)
            return
        prev = out[-1] if out else None
        if prev and can_take_host(prev) and near_enough(gap_of(prev, p), p):
            fold(prev, p, forward=False)
            return
        out.append(p)

    out, pend = [], []
    for it in rows:
        if small(it):
            pend.append(it)          # 攒着，等它后面那条来决定收到哪去
            continue
        if pend:
            if can_take_host(it):
                # ★ 2026-11-09 修：原来只要 pend 里**最后一条**挨得近，就把 pend
                #   全部折进来。pend 里攒的不一定都挨着 —— 11-08 那天它攒了
                #   13:04 的一条 8.8 分钟概括和 13:40 的一条 1 分钟听歌，
                #   后者接上了 13:42 那条长行，于是前者也被一起拽过去，
                #   长行的开始从 13:42 变成 13:04，**和它上面那行重叠了 9 分钟**
                #   （重复记账，合计没变但看着就是两行同时段）。
                #   现在从后往前一条条判，接不上的就停。
                tail, anchor = [], it
                for p in reversed(pend):
                    # ★ 同样放行负数（叠着）：碎片的上半截被 anchor 盖着、
                    #   下半截露在它前面，这种"交叠"是最该并的一种。
                    if near_enough(gap_of(p, anchor), p):
                        tail.append(p)
                        anchor = p
                    else:
                        break
                if tail:
                    # tail 是从近到远排的，forward 折"最后折的赢" —— 正好
                    # 最后折到最早那条，长行的开始落在最前面那条的起点上
                    for p in tail:
                        fold(it, p, forward=True)
                    done = {id(p) for p in tail}
                    pend = [p for p in pend if id(p) not in done]
            for p in pend:
                settle(out, p)
            pend = []
        out.append(it)

    for p in pend:                   # 末尾还没着落的，只能并进前面的
        settle(out, p)
    return out


def static_version() -> int:
    """ui/static 下所有文件的最新修改时间（毫秒）。

    服务端自己拿它跟自己比：一发现变了，就顺着长连接告诉页面"该刷新了"。
    只读文件时间戳，不碰配置、不碰数据。
    """
    newest = 0.0
    for base, _dirs, files in os.walk(STATIC_DIR):
        for name in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(base, name)))
            except OSError:
                pass
    return int(newest * 1000)


# ---------- 样式更新通知（只为我改界面时用，不是产品功能） ----------
#
# 页面是个网页，改了 ui/static 里的样式或脚本，页面自己不重新加载就看不到。
# 这个开关一句话：**开着 = 我改完界面，你那边不用动手就看到了；
# 关掉 = 谁也不检查、也不推，界面长什么样就是什么样。**
#
# 当前 False（2026-10-29 17:08 用户选的"现在就关"）——所以现在改任何
# ui/static 里的文件，都要明确提醒用户"按一次 F5"。
# 要连着改界面时把它改回 True 再重启界面服务：
#   · 后台线程每秒 stat 一次 ui/static，变了顺着长连接推一声
#   · 关着的时候 /api/events 直接回 204，按 SSE 规范浏览器收到 204 就不再重连
# 留这个开关而不是把代码删掉：删了以后想再改一次界面，还得把这套重写一遍。
#
# 用 SSE（Server-Sent Events）而不是轮询：浏览器自带 EventSource，不用装库；
# 只要服务端 → 页面单向推送，比 WebSocket 轻。一个页面只占一条连接，
# 文件没动的时候这条连接上什么都不传（只每 15 秒发个注释当心跳）。
HOT_RELOAD = False

SCAN_INTERVAL = 1.0      # 开着的时候，后台线程多久看一次文件时间戳（微秒级开销）
HEARTBEAT = 15.0         # 这么久没说话就发个空注释，好知道对面还在不在

_subs: set = set()                      # 每个连着的页面一个队列
_subs_lock = threading.Lock()


def _publish(version: int) -> None:
    """把新版本号塞给每个连着的页面；塞不进去（队列满了）说明它还没处理完。"""
    with _subs_lock:
        targets = list(_subs)
    for q in targets:
        try:
            q.put_nowait(version)
        except Exception:
            pass


def _watch_static() -> None:
    """后台线程：文件一变就通知。只在真变了的时候说话。"""
    last = static_version()
    while True:
        time.sleep(SCAN_INTERVAL)
        now = static_version()
        if now != last:
            last = now
            _publish(now)


def start_watching() -> None:
    if not HOT_RELOAD:
        return
    threading.Thread(target=_watch_static, name="static-watch", daemon=True).start()


def load_config() -> dict:
    ensure_config()                     # 第一次运行：从 config.example.json 复制一份
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return {k: v for k, v in cfg.items() if not k.startswith("_")}


def load_raw() -> dict:
    """连 _ 开头的注释键一起读，写回时要原样保留（那是给人看的说明书）。"""
    ensure_config()
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def dump_config(raw: dict) -> str:
    """自己拼 JSON 而不是 json.dump 整个字典：为了在每项之间留一个空行。

    配置文件是给人看的，挤成一坨 60 行没人愿意打开。顺序就是 dict 的顺序，
    所以原文件里的先后关系不会被改动。
    """
    chunks = []
    for k in raw:
        body = json.dumps({k: raw[k]}, ensure_ascii=False, indent=2)
        chunks.append(body[1:-1].strip("\n"))
    return "{\n" + ",\n\n".join(chunks) + "\n}\n"


def public_values(raw: dict) -> dict:
    """只下发界面认识的键；data_dir 换成绝对路径，免得用户还要猜在哪。"""
    out = {}
    for k in schema.PUBLIC_KEYS:
        if k in raw:
            out[k] = raw[k]
        else:
            # ★ 2026-11-15：老配置里没有的键，用 schema 里写的 default 顶上。
            #   否则新加一项设置时，界面上那一格是空的，加减号也点不动。
            d = schema.FIELDS_BY_KEY.get(k, {}).get("default")
            if d is not None:
                out[k] = d
    if "data_dir" in out:
        out["data_dir"] = os.path.join(ROOT, out["data_dir"])
    # ★ 2026-11-07：配色只剩 深色 / 浅色 / 时光集（春庭删了）。老配置里可能还写着
    #   "garden" —— 认不出来就落到默认的时光集。否则设置页一段选项都不亮
    #   （值不在 options 里，等于"没选中"），而页面却按一张已经不存在的配色表渲染。
    ok = {o["value"] for o in schema.FIELDS_BY_KEY["theme"]["options"]}
    if "theme" in out and out["theme"] not in ok:
        out["theme"] = "photo"
    return out


def loaded_values() -> dict:
    """采集器开工时实际读到的配置（它自己写的 logs\\.cfg-loaded.json）。

    读不到（采集器还没跑过 / 刚删了日志）就返回 {} —— 这时没法判断
    哪些改动没生效，宁可什么都不报，也别瞎报一项吓人。
    """
    try:
        with open(CFG_LOADED_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    vals = d.get("values") if isinstance(d, dict) else None
    return vals if isinstance(vals, dict) else {}


def _same(a, b) -> bool:
    """比两个设置值算不算"同一个"。

    标签类的数组要按"内容"比，不能按顺序比：用户删掉一个再加回去，
    数组顺序变了但意思没变，不该算成"改了还没生效"。
    """
    if isinstance(a, list) and isinstance(b, list):
        sa = sorted(str(x).strip().lower() for x in a)
        sb = sorted(str(x).strip().lower() for x in b)
        return sa == sb
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    return a == b


def pending_keys(raw: dict, loaded: dict) -> list:
    """哪几项「改了、但采集器手上的还是旧值」。

    判据是「当前配置 vs 采集器开工时读到的」，不是「改过没有」——
    所以 300 → 315 → 300 改回来之后，这里自然就空了。
    """
    if not loaded:
        return []
    cur = public_values(raw)
    out = []
    for f in schema.FIELDS:
        if f.get("apply") != "restart":
            continue
        k = f["key"]
        if k not in cur or k not in loaded:
            continue          # 采集器那份里没这个键（多半是旧版本写的），比不了就不报
        if not _same(cur[k], loaded[k]):
            out.append(k)
    return out


def apply_patch(patch: dict) -> tuple:
    """校验 + 落盘。返回 (新配置原文, 实际变化的键)。任一键非法就整个不生效。"""
    if not isinstance(patch, dict) or not patch:
        raise ValueError("请求要是一个非空对象，形如 {\"theme\": \"light\"}")
    if len(patch) > 40:
        raise ValueError("一次改太多了")

    clean = {}
    for k, v in patch.items():
        val, err = schema.validate(k, v)
        if err:
            raise ValueError(err)
        clean[k] = val

    with CFG_LOCK:
        raw = load_raw()
        changed = [k for k in clean if raw.get(k) != clean[k]]
        if changed:
            for k in changed:
                raw[k] = clean[k]
            tmp = CONFIG_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(dump_config(raw))
            os.replace(tmp, CONFIG_PATH)   # 原子替换，不会出现写一半的文件
    return raw, changed


def request_reload() -> dict:
    """请托盘把采集器重开一遍，并等它回执。返回 {ok, sec} 或 {ok: False, error}。"""
    rid = f"{time.time():.3f}-{os.getpid()}-{random.randint(1000, 9999)}"
    logs = os.path.dirname(RESTART_FILE)
    os.makedirs(logs, exist_ok=True)

    with RESTART_LOCK:
        # 先清掉上一轮的回执，否则会把它误当成"这次成功了"
        for p in (RESTARTED_FILE, RESTART_FILE):
            try:
                os.remove(p)
            except OSError:
                pass

        tmp = RESTART_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"id": rid, "at": time.time()}, f, ensure_ascii=False)
        os.replace(tmp, RESTART_FILE)      # 原子写，托盘不会读到半个文件

        t0 = time.time()
        deadline = t0 + RESTART_WAIT
        picked = False
        while time.time() < deadline:
            # 托盘每 2 秒扫一次信号文件、取走就删。3 秒还没人取，说明它没在跑，
            # 这时候别让用户对着按钮干等满 15 秒。
            if not picked:
                if not os.path.exists(RESTART_FILE):
                    picked = True
                elif time.time() - t0 > 3.0:
                    try:
                        os.remove(RESTART_FILE)    # 没人接的信，别留在那儿
                    except OSError:
                        pass
                    return {"ok": False,
                            "error": "没找到正在运行的程序（托盘）。双击「启动.bat」"
                                     "把它开起来，再点一次。"}
            try:
                with open(RESTARTED_FILE, "r", encoding="utf-8") as f:
                    got = json.load(f)
            except (OSError, ValueError):
                got = None
            if got and got.get("id") == rid:
                return {"ok": bool(got.get("ok")),
                        "sec": got.get("sec"),
                        "error": got.get("error")}
            time.sleep(0.15)

    return {"ok": False,
            "error": "信号发过去了，但等 15 秒没收到回执。看 logs\\tray.log 里有没有报错。"}


# ---------------------------------------------------------------
# 每日背景照片（2026-11-01 傍晚，用户提的）
#
# 「每天从 img/背景 里随机挑一张当整页背景，选定之后这一天就固定，
#   以后再打开这一天还是这张。只有新的一天才会重新随机。」
#
# ★ 为什么要**存下来**，而不是拿日期做哈希算一个：
#   哈希看着更省事（不落盘、天然稳定），但它把"哪天用哪张"绑死在
#   文件夹里现有几张图上 —— 以后往 img/背景 加一张、删一张，
#   所有历史日子的背景会整体错位，昨天还是花海，今天翻开变成星空。
#   用户要的是「选定就不会换」，那就得真的把选择记下来。
#
# ★ 存哪：data/scenery.json，一天一个键。和一个月的记录文件放在一起，
#   备份 / 换电脑时跟着 data 目录一起搬，不会丢。
# ---------------------------------------------------------------

def bg_pool() -> list:
    """img/背景 里能用的照片，按名字排序 —— 顺序固定，结果才可复现。"""
    try:
        names = os.listdir(BG_DIR)
    except OSError:
        return []
    return sorted(n for n in names
                  if n.lower().endswith(BG_EXTS) and not n.startswith("."))


def scenery_key(day: str, slot: str = "") -> str:
    """账本里的键。空 slot = 整页背景；有 slot = 总结区里某一张卡。

    ★ 为什么要加 slot：2026-11-02 深夜用户要「日记和新增各成一个框，
      两个框的背景也是从 img/背景 随机选的」。一张卡也得"选定不换"，
      所以也得记账 —— 只是在同一个键后面挂个后缀，还是那一本账。
    """
    return day if not slot else f"{day}#{slot}"


def scenery_pick(data_dir: str, day: str, slot: str = "") -> str:
    """这一天（某个位置）的背景照片。第一次问就随机选一张并记账，之后永远同一张。"""
    pool = bg_pool()
    if not pool:
        return ""
    key = scenery_key(day, slot)
    path = os.path.join(data_dir, SCENE_FILE)
    with SCENE_LOCK:
        picks = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                obj = json.load(f)
            if isinstance(obj, dict):
                picks = {k: v for k, v in obj.items() if isinstance(v, str)}
        except (OSError, ValueError):
            picks = {}      # 没有账本 / 账本坏了：当成空的，下面重记
        name = picks.get(key, "")
        if name in pool:
            return name     # 记过、图还在 —— 原样返回，这就是"不会换"
        # 同一天里已经用掉的：整页一张 + 两张卡各一张。
        # 三张尽量都不一样 —— 卡片和它身后的整页背景撞成同一张，
        # "两个框各有自己的照片"这件事就看不出来了。图不够时就允许重复。
        used = {picks.get(scenery_key(day, s), "")
                for s in ("",) + SCENERY_SLOTS}
        used.discard("")
        free = [n for n in pool if n not in used] or pool
        name = random.choice(free)
        picks[key] = name
        try:
            os.makedirs(data_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(picks, f, ensure_ascii=False, indent=0, sort_keys=True)
            os.replace(tmp, path)   # 原子替换：写到一半断电也不会留下半个账本
        except OSError:
            # 写不进去也要能用：这次选的结果照样返回，只是下次会再选一张。
            # 宁可"偶尔换一张"，也不要"背景直接没有"。
            pass
        return name


def is_day(s: str) -> bool:
    return (len(s) == 10 and s[4] == "-" and s[7] == "-"
            and s.replace("-", "").isdigit())


# ---------------------------------------------------------------
# 一天的全部展示数据（2026-11-02 从 do_GET 里抽出来）
#
# ★ 为什么要抽成一个函数：现在有两个地方要这一天的表格 ——
#   ① 界面 GET /api/day；② 写日记时给模型看的素材。
#   如果各写一份，迟早出现"表格上删掉的那行、日记里还在说"这种事。
#   这个项目已经为「两套规则」栽过两次（HH:MM 的解析、合并正文的拼接）。
#   宁可搬一次代码，也不要留第二份口径。
# ---------------------------------------------------------------

def _sessions_for_day(cfg: dict, data_dir: str, date: str) -> list:
    """这一天（`day_start` → 次日同一钟点）的原始记录，已经裁到边界内。

    ★ 2026-11-08：真正的读法搬到 ui/sessions.py 了 —— 那里是「进程会话表」，
      日记和搜索都从它取数。用户原话：「这里的数据也是从进程时间获取的，
      日记上也是，只是日记还获取开始和结束时间。你的内部应该有一个自己的表，
      需要记录的进程开始时间，结束时间，时长，当时的现实时间都记好，
      之后日记和这个搜索都是根据这个表进行修饰的」。
      这里只做转发，行为一个字没变 —— 想弄明白「一天从几点算起、跨午夜
      为什么不劈成两行」，看 sessions.for_day 的注释。

    ★ 返回的时间是**字符串**（"2026-11-06T23:41:00"），因为下面立刻要切
      `[11:16]` 拿「23:41」显示。搜索要算时长，用的是 sessions.in_range，那边给 datetime。
    """
    return sessions.for_day(cfg, data_dir, date)


def build_day(cfg: dict, data_dir: str, date: str) -> dict:
    """某一天：表格行 + 全天挂着 + 合计 + 分程序分布 + 手写的那句总结。"""
    rows = []
    allday = []
    # ★ 2026-11-01 夜：账目改成**按 sid 记**，不再是两个平行列表。
    #   因为现在用户可以删掉一行、改一行的时间，而"这一行代表哪几条
    #   原始记录"只有 sid 说得清（见 _account）。
    span_of = {}         # sid -> 这一段的区间（算并集用）
    app_of = {}          # sid -> 属于哪个程序（「主要花在哪」用）
    always_on = cfg.get("always_on_apps", [])
    for s in _sessions_for_day(cfg, data_dir, date):
        end = s.get("end")
        b = span_bounds(s.get("start"), end)
        app = renamed(s.get("exe", ""), s.get("app", ""))
        # titles 是 2026-10-31 之后的数据才有；老记录只有最后一个 title
        titles = s.get("titles") or ([s["title"]] if s.get("title") else [])
        item = {
            "start": s["start"][11:16],
            "end": end[11:16] if end else None,
            # ★ 这一行的结束落在第二天（2026-11-07）：一天现在从 08:00 算起，
            #   22:00→00:40 那种是**一条**，钟点看着像倒着走（22:00 → 00:40）。
            #   页面靠这一位知道它是跨了午夜，加个「+1」小标记，别让人以为倒着走。
            "next": bool(b and b[1].date() != b[0].date()),
            "app": app,
            "exe": os.path.basename(s.get("exe", "")),
            "title": s.get("title", ""),
            "details": pick_details(
                app, titles, normalize_exe(os.path.basename(s.get("exe", "") or ""))),
            "ongoing": end is None,
            "sec": span_sec(s.get("start"), end),
            # 用户补充说明挂在这一行上。取第一条原始记录的 sid：
            # 后面不管怎么拼、怎么并，这一行代表的都是"从这条开始的那段"。
            "sid": s.get("sid") or s["start"],
            # 这一行盖住的原始记录。一条原始记录就是它自己；
            # 往上合并时由 _sids_of 一路并上去（删/改都要落到这一串）
            "sids": [s.get("sid") or s["start"]],
            "_b": b,             # 只在服务端用来判断「挨得近不近」，不发给页面
        }
        if any(k and k in item["app"] for k in always_on):
            allday.append(item)
            continue
        rows.append(item)
        if b:
            span_of[item["sid"]] = b
            app_of[item["sid"]] = item["app"] or item["exe"] or "（未知）"

    # ★★ 2026-11-15：三级合并（碎片拼接 → 时段概括 → 小碎片归位）换成一条规则。
    #   用户原话：「这几个本质其实就是一个软件运行多久才写到上面……我认为直接
    #   变成一条设置，时间超过多少就写上去就行」。于是设置里只剩「最短写成一行」
    #   一项（min_row_sec），判据全在 merge_by_app 里，见它的说明。
    #   group_episodes / absorb_small / merge_same_episodes 暂时留着不调用 ——
    #   里面记着大量的坑，删了可惜，回滚时也省事。
    ed = edits.load(data_dir, date)       # 用户删过/改过/补过的（可能没有）
    mine = notes.load(data_dir, date)     # 用户自己补的说明（可能没有）
    # 用户动过的那几行，多短都不能丢 —— 丢了不光那一行没了，他的改动也没地方落
    keep_rows = {k for k, v in ed.items() if not (v or {}).get("add")} | set(mine)

    t_row = float(cfg.get("min_row_sec", 900) or 0)
    rows = merge_by_app(rows, t_row, keep_rows)
    allday = merge_fragments(allday, 300)
    for it in rows + allday:
        # 「干了啥」的具体内容：一句主显示。
        # ★ 2026-11-01 用户：「红色矩形中的文字没必要写」+「别太单调，
        #   要有日记风格」。所以两点改动：
        #   ① 不再报「等 N 个」（计数不是内容，全貌在悬停的 details 里）；
        #   ② 单程序行把动词提到前面 —— 「看视频，某视频」是一串标签，
        #      「在视频网站看某视频」才是一句话。时段行（「A、B」）是并列，
        #      动词提不进去，仍然用逗号接内容。
        ds = it.get("details") or []
        it["detail"] = ds[0] if ds else ""
        it["more"] = max(0, len(ds) - 1)     # 保留在数据里，表格不显示
        it["joiner"] = "，"
        if it.get("episode"):
            # ★ 时段行（「A、B」）原本只能把内容吊在末尾，读起来是清单。
            #   现在先看内容能不能归到具体某个程序上，再倒装成一句话：
            #   「在视频网站看《燕云》，顺手开着Edge」。
            #   拼不出来（名字认不出 / 内容是个指令）就退回旧写法。
            sent = episode_sentence(it.get("parts"), it.get("dmap"), ds)
            if sent:
                it["app"], it["detail"], it["joiner"] = sent
        else:
            lit = as_phrase(it.get("app", "")) if it["detail"] else ""
            if lit:
                it["app"], it["joiner"] = lit, ""
        # 这一行的身份（用户补充说明挂在这上面）。sid 不再单独发出去，
        # key 就是它 —— 少一个字段，前端也少一处可能用错。
        it["key"] = it.pop("sid", "") or ""
        note = mine.get(it["key"])
        if note:
            it["note"] = note
        # ★ 这一行有没有跨过午夜（2026-11-07）：合并/拖动之后 _b 才是准的，
        #   所以统一在这里重算一遍 —— 上面初始那一份只对"原封不动"的行有效。
        bb = it.get("_b")
        it["next"] = bool(bb and bb[1].date() != bb[0].date())
        # ★★ _b 不能在这里 pop（2026-11-07 修）：下面 _account 里"拖到一起合并"
        #   要靠它比谁早谁晚。一天从 08:00 算起之后，跨午夜的行是合法的
        #   （22:00 → 00:38），只能拿 datetime 比；如果只剩 "HH:MM" 字符串，
        #   "00:38" < "19:47"，用户那次合并就把 4 小时并成了 1 分钟。
        #   所以留到函数末尾、真的发出去之前再删（见下面 pop("_b")）。
        # 内容归属只是拼句子时的中间量，拼完就没用了 —— 别跟着发出去
        it.pop("dmap", None)

    # 用户删掉的、改过时间的，在这里生效，合计与分布跟着重算。
    # total 只算表格里的行；「全天挂着」那些是背景，不算进来（span_of
    # 里本来就没有它们）。
    # ★ 2026-11-15：被 merge_by_app 丢掉的短段也要从合计里扣 —— 用户选的是
    #   「真的不写」，那合计就得跟着表格走，不能表上 6 小时、合计写 7 小时。
    kept_sids = set()
    for it in rows:
        kept_sids.update(it.get("sids") or [])
    gone = set(span_of) - kept_sids
    rows, total, groups = _account(rows, ed, date, span_of, app_of, gone)
    # sids 是记账用的中间量，_b 是 datetime（进不了 JSON）——
    # 到这里活儿都干完了（合并、改时间都用过它们了），一起删掉。
    # ★ 2026-11-15：这一行**真实落在哪几段**，换算成「这一天里的第几分钟」
    #   （0 = day_start，1440 = 次日同一点）。datetime 进不了 JSON，只能在这儿转。
    #   表格上「16:35 – 18:18」是首尾，中间那 8 段才是真实在场 —— 页面拿这个
    #   画刻度条（用户 2026-11-15 选的：看得出零碎，就不像"叠着"）。
    #   ★ 必须**按秒算**，不能只取 HH:MM：11-13 那天有几十段只有 20–40 秒，
    #     只取分钟的话起止会落成同一个数（[707, 707]），画出来宽度是 0 —— 那些
    #     「14 段」里有一半是零长度的假段。
    #   ★ 顺手抹掉 0.01 分钟以下的：那已经不是"段"，是误差。
    t0 = dayclock.bounds(date, cfg)[0]
    for it in rows + allday:
        it.pop("sids", None)
        it.pop("_b", None)
        segs = []
        for a, b in (it.pop("_segs", None) or []):
            x = max(0.0, min(1440.0, (a - t0).total_seconds() / 60.0))
            y = max(0.0, min(1440.0, (b - t0).total_seconds() / 60.0))
            if y - x > 0.01:
                segs.append([round(x, 2), round(y, 2)])
        it["segs"] = segs
    return {
        "date": date, "rows": rows, "allday": allday,
        # 总结区那句手写的话。和行的 note 存在同一张表里，
        # 只是键不一样（见 ui/notes.py 的 SUMMARY_KEY）
        "summary": mine.get(notes.SUMMARY_KEY, ""),
        "total": total, "groups": groups,
        # ★ 一天从几点算起（分钟，08:00 → 480），2026-12-10 加的。
        #   diary_rule 要用它把「00:02」认成这一天的第 962 分钟 —— 少了这个数，
        #   零点后的那截就会被排到最前面、当成「前一夜」（见下面 build 里的说明）。
        "day_start": dayclock.start_min(cfg),
    }


def app_aliases(cfg: dict) -> dict:
    """把配置里那张「别名表」读成 dict。

    写法是一行一条：`图上出现的名字 = 想显示的名字`

    ★ 为什么改个名和"合并两块"是同一件事：
      两个不同的名字，右边都写成同一个名字，它们就成一块了。
      「J 肉鸽游戏 = 玩肉鸽游戏」既是改名也是合并 —— 一次做完。

    ★ 为什么会有"同一件事两个名字"：归类名来自 names/dictionary.json 和
      names/overrides.json，而改过名之后**历史记录里还是旧名字**。
      他某天看到「同一个游戏 11 小时」和「同一个游戏 2.5 小时」两块、
      「看番」和「videob新」两块，根子全在这：数据没变，是名字前后不一样。
      （这也是为什么这张表不该放进 names/ —— 它不是"怎么命名"，
       是"这些名字用户认为是同一件事"，只影响这一页，不影响表格。）

    只解一层，不跟着链往下跑：写错了不会绕成环，也省得猜用户想几层。
    """
    out: dict = {}
    for line in (cfg.get("app_aliases") or []):
        if not isinstance(line, str) or "=" not in line:
            continue          # 空行、写错的，跳过就行 —— 这里不该让页面挂掉
        src, dst = line.split("=", 1)
        src, dst = src.strip(), dst.strip()
        if src and dst and src != dst:
            out[src] = dst
    return out


def _is_always_on(cfg: dict, s: dict) -> bool:
    """这条会话是不是「全天挂着」的那类（输入法、微信、QQ……）。

    它们在日记表格上本来就不计入合计 —— 是背景不是事。搜索要是把它们算成
    一大块，整张图上会有一块和「你干了什么」完全无关的色块。

    ★ 两个字段一起看：always_on_apps 里写的是「微信」「QQ」这种口语名，
      进程本名（name）和采集时的名字（app）哪个撞上都算。
      代价是「QQ」会连「QQ音乐」一起命中 —— 和日记那边的判断保持一致，
      改了这边不改那边，两页的数字又会打架。
    """
    keys = cfg.get("always_on_apps") or []
    hay = f"{s.get('name', '')} {s.get('app', '')}"
    return any(k and k in hay for k in keys)


def _manual_stats(data_dir: str, d0, d1) -> dict:
    """这段时间里用户补的手记：一共多久、几条、摊在几天。

    ★ 搜索页**不画**手记（2026-11-08 用户定）。理由三条，都是他那张图上的：
      ① 手记是「电脑上没记录」那段时间的补丁，不是一个程序。和程序平级排进
         同一层，同一件事就会有两三块（他补时写「玩肉鸽游戏」，程序叫
         「玩肉鸽游戏」），看着像漏合并；
      ② 最占地方的是一条四五个小时的流水账（「11点起床，之后去食堂…」），
         它自己就是一堆事的合集，画成一块回答不了「时间花在哪」；
      ③ 「睡觉 1.5 小时」是残缺值 —— 真睡了八小时，电脑前只留下 1.5 小时的
         痕迹，画出来等于说「那天只睡了一个半小时」。
    但摘要里要报一句「另有 X 小时是你补的手记」—— 那句话回答的是
    「这张图**少算了**多少」，不是「里面有什么」。

    ★ 为什么单独读 edits、不跑 build_day：build_day 是日记的成品，为了报
      一句话把整个区间（可能 400 天）的表格都算一遍不值当。
      手记的算法只有一行：edits 里 add=1、起止合法的，时长 = 起止之差
      —— 和 _account 里造手记行那一段是同一个算法（见那里的注释）。
    """
    sec = n = 0
    days = set()
    d = d0
    while d <= d1:
        ds = d.strftime("%Y-%m-%d")
        for e in edits.load(data_dir, ds).values():
            if not e.get("add"):
                continue
            s, t = e.get("s"), e.get("e")
            if not (s and t and edits.span_ok(s, t)):
                continue              # 文件可以手改，改坏了就当没这条
            got = (edits.to_min(t) - edits.to_min(s)) * 60
            if got <= 0:
                continue
            sec += got
            n += 1
            days.add(ds)
        d += timedelta(days=1)
    return {"sec": sec, "n": n, "days": len(days)}


def search_span(cfg: dict, data_dir: str, d0, d1) -> dict:
    """一段时间里，每个进程各占多久（给「搜索」那一页画方块用）。

    ★★ 2026-11-08 用户定调：「按进程分，短视频就叫短视频，单机游戏叫单机游戏，不要按
       日记上。这里的数据也是从进程时间获取的，日记上也是，只是日记还获取
       开始和结束时间。你的内部应该有一个自己的表……之后日记和这个搜索
       都是根据这个表进行修饰的。」

    所以这里**不再借 build_day**（那是日记的成品：名字叫「玩单机游戏」，
    碎片合过、手记贴过、删掉的行扣过）。搜索直接读 ui/sessions.py 的进程
    会话表，只做一件事：按进程归堆。

    三个直接后果，都是这次要的：
      ① 名字是进程本名 ——「单机游戏」「短视频」「视频站」，不是「玩单机游戏」
         「刷短视频」。名字来自 names/programs.json，和日记那张名字表分开；
      ② 同一个 exe 永远合成一块 —— 不必再猜「这两个名字是不是一件事」。
         视频站（视频站.exe）和 videob（videob.exe）是两个程序，就分两块；
         「J 肉鸽游戏」和「玩肉鸽游戏」是同一个 exe，天然一块。
         所以 app_aliases 默认不需要了 —— 它还留着，只给「同一个程序的两个
         exe」这种真需要人工判断的情况用；
      ③ 日记里删掉的行、改过的时间**不影响这里**。这不是漏了：
         日记是「我确认过的账」，搜索是「进程实际记到了什么」。
         真想让搜索也听改动，那是另一个开关，不是把两层又揉回去。

    返回：
      days  [{date, total, apps:[{app, sec}]}]   逐日分项。**页面不按天画**
            （2026-11-08 用户要求整段时间一张图），但这里面带着：
            测试靠它核对「分项之和 = 那天的数」，overlap 检测也靠它。
      apps  [{app, sec, ndays, exes}]   整段时间各进程合计，多的在前。
            ndays = 这个进程在几天里出现过 —— 一层图看不出「天天干还是集中
            一天」，这个数就是把那条信息补回来的地方（悬停时显示）。
            exes = 归属这个名字的 exe 键（gamea / videoa）。搜索页「按名字
            查」靠它认账：用户打「单机游戏」和打「gamea」是同一件事。
      total 各进程相加（**不含手记**、不含「全天挂着」的那些）
      manual {sec, n, days}        手记一共多少、几条、摊在几天里（见 _manual_stats）
      overlap [日期]               原始记录自己就重叠的日子（并行记账的遗留）

    ★ 手记不画进图里，只在摘要报一句总数（理由见 _manual_stats）。
    ★ 「全天挂着」的程序不算进来，理由见 _is_always_on。
    """
    alias = app_aliases(cfg)
    rows = [s for s in sessions.in_range(cfg, data_dir, d0, d1)
            if not _is_always_on(cfg, s)]

    acc: dict = {}            # 名字 -> {"sec": 秒, "days": {日期}, "exes": {exe 键}}
    per_day: dict = {}        # 日期 -> [会话]
    for s in rows:
        name = alias.get(s["name"], s["name"])
        ek = s.get("exe_key") or ""
        e = acc.get(name)
        if e is None:
            acc[name] = {"sec": s["sec"], "days": {s["day"]}, "exes": {ek} if ek else set()}
        else:
            e["sec"] += s["sec"]
            e["days"].add(s["day"])      # 按天去重：同一天好几条只算一天
            if ek:
                e["exes"].add(ek)
        per_day.setdefault(s["day"], []).append(s)

    days: list = []
    overlap: list = []
    for ds in sorted(per_day):
        items = per_day[ds]
        # 同一天里同名分项先合起来（一个程序一天可能被切成十几段）
        # ★ 累加用 float、最后才取整：每条记录先 int() 会一条丢零点几秒，
        #   一天几十条就丢掉几十秒 —— 真数据上实测差过 38 秒，用户对不上。
        merged: dict = {}
        for s in items:
            k = alias.get(s["name"], s["name"])
            merged[k] = merged.get(k, 0.0) + s["sec"]
        apps = sorted(({"app": k, "sec": int(round(v))} for k, v in merged.items()),
                      key=lambda x: (-x["sec"], x["app"]))
        days.append({"date": ds, "total": sum(a["sec"] for a in apps), "apps": apps})
        # ★ 10-29 那种「并行记账」的日子：同一时刻开了好几个窗口，各记一条，
        #   相加会远大于真实经过的时间（那天 12.6 小时被记成 38 小时）。
        #   方块图的面积是按各进程画的，所以那天会特别大 —— 不是画错了，
        #   是数据本身如此。这里只把日子挑出来，让页面上能说一句，不替它改数
        #   （改了就是骗人）。
        raw = sum(s["sec"] for s in items)
        union = merge_span([(s["start"], s["end"]) for s in items])
        if union and raw > union * 1.10:
            overlap.append(ds)

    return {
        "from": d0.strftime("%Y-%m-%d"), "to": d1.strftime("%Y-%m-%d"),
        "days": days,
        "apps": sorted(({"app": k, "sec": int(round(v["sec"])), "ndays": len(v["days"]),
                        # exe 键（gamea / videoa / msedge）：搜索页「按名字找」
                        # 也拿它当名字比 —— 用户可能打中文名，也可能打 gamea。
                        "exes": sorted(v["exes"])}
                        for k, v in acc.items()),
                       key=lambda x: (-x["sec"], x["app"])),
        "total": int(round(sum(v["sec"] for v in acc.values()))),
        "manual": _manual_stats(data_dir, d0, d1),
        "overlap": overlap,
    }

def prev_diary_hint(data_dir: str, date: str) -> dict:
    """看「今天」这一页时，顺手告诉界面：昨天的日记写好了。

    ★ 为什么要有这个：自动写日记发生在**这一天结束之后**（day_start + 5 分钟，
      默认 08:05），写的是**刚结束的那一天**。早上打开软件看到的是"今天"，
      昨天那篇写好了却没有任何入口提示 —— 等于白写。
      这里只在"当天还没有日记、昨天有"的时候给一句，别的地方不给。
    """
    today = dayclock.today(load_config())
    if date != today:
        return {}
    try:
        y = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        return {}
    if diary.load(data_dir, date):
        return {}
    rec = diary.load(data_dir, y)
    if not rec:
        return {}
    return {"date": y, "title": rec["title"], "src": rec["src"]}

# ---------------------------------------------------------------
# 写日记：调模型 + 每天自己写（2026-11-02，用户第十一轮）
#
# 「每天可以根据一天的时间安排进行自动总结……真的像日记一样的语言文字，
#   每天晚上 12 点自动总结，这个方式允许可以联网实现，就是可以有个按钮，
#   按一下这个按钮就检测有没有网络，有网络就可以开始自动总结」
#
# 所以这里有两个入口、一条路：
#     · 按钮（POST /api/diary）—— 先检网络，再写
#     · 定时的（diary_tick）—— 这一天结束（day_start）之后 5 分钟写那一篇
#   两个入口走同一个 generate_diary()，不许各写一份提示词。
#
# ★ 为什么不是零点那一刻：零点那一刻采集器还在结算、商店也在写盘，
#   更关键的是 —— 这一天要到 day_start（默认 08:00）才结束。
#   00:05 写出来的那篇缺了零点后那一两个小时，却已经标成完整、永不重写
#   （2026-12-10 实测 20 篇全部少报，平均 1.25 小时）。
# ---------------------------------------------------------------

# ---------------------------------------------------------------
# 「点通知以后要补哪一天」—— 一句话的交待，只活在内存里
#
# 用户 2026-11-06 的原话：「点右下角打开页面补全之后并没有给我前一天时间段让我补，
# 而是给我打开页面了」。通知上写着「点这里打开补一下」，点开却只是个首页，
# 他还得自己去找——那这条通知就只干了一半的活。
#
# 托盘是弹通知的人，页面是干活的人，两个进程谁也不认识谁。中间只能靠这条：
#   托盘点通知 → POST 一句「补 2026-11-05」→ 打开界面
#   页面一获得焦点 → GET 一句 → 直接端出那一天的第一段
#
# ★ 不落盘：它是"刚才那一下点击"的意思，不是待办事项。程序重启了就该忘掉，
#   否则明天开机凭空冒出一个补昨天的面板，他会以为闹鬼。
# ★ 不用文件而用内存：托盘和界面服务是两个进程，写文件还得处理"谁先读到、
#   谁负责删"，而这条消息本来就只有几分钟的寿命。
# ★ 带时间戳是给前端去重：同一句话读两遍（focus 一次、轮询一次）只许开一次。
# ---------------------------------------------------------------
FILL_PENDING = {"date": "", "at": 0.0}
FILL_PENDING_TTL = 600             # 10 分钟没被取走就作废（他点了又去干别的了）

# ---------------------------------------------------------------
# 「把补全小窗开到哪一天」的待取件（2026-11-06，用户第三十八轮）
#
# 用户原话：「点开始补全后直接把图片这个放在桌面右下角，而不是先打开这个
# 界面，出现这个界面的右下角」。
#
# 页面在浏览器里，开不了本机窗口 —— 只能求托盘。方向是 页面 → 服务端 → 托盘，
# 和上面那条（托盘 → 服务端 → 页面）正好相反。
# ★ 为什么另开一个字典而不是复用 FILL_PENDING：两条消息的**消费者不同**。
#   pending 由浏览器读，浏览器会问两遍，所以只能只读；card 的消费者是托盘，
#   一次点击只该开一个窗，所以取走即清空。挤在一个字典里，迟早会有一次读错人。
# ---------------------------------------------------------------
FILL_CARD = {"date": "", "at": 0.0, "took": 0.0}

# ---------------------------------------------------------------
# 「把英文名那张卡亮到哪一天」的待取件（2026-12-17 加）
#
# 和上面 FILL_PENDING 同一条路：托盘点的那条英文提醒，窗口本来就开着的话
# 网址带不进去（只把旧窗口提到前面），所以 POST 一句话；页面拿到焦点 /
# 每分钟轮询时来问，问到了就翻到那天、端出英文名卡。
# 同样不落盘：只是"刚才那一下点击"的意思，重启就该忘。
# ---------------------------------------------------------------
NAMES_PENDING = {"date": "", "at": 0.0}

DIARY_LOCK = threading.Lock()      # 同一时刻只写一篇（按钮和定时撞上时排队）
# ★ 2026-12-10 改：原来这里是 DIARY_AUTO_AFTER = "00:05"，到点就写「昨天」。
#   可这一天要到 day_start（默认 08:00）才结束 —— 00:05 写出来的那篇缺了
#   零点后那一两个小时，还被标成「写完整了」永不重写。实测 20 篇全部少报
#   （平均 1.25 小时，最多 2.3），12-09 那篇写「凌晨十二点刚过才关电脑」，
#   实际 00:37 还在用。现在改成「这一天真正结束之后，再等几分钟」触发，
#   钟点不再是写死的字符串，改 day_start 也不用跟着改这里。
DIARY_AUTO_GRACE_MIN = 5          # 一天结束后再等几分钟写（给采集器留封口时间）
DIARY_RETRY_SEC = 1800             # 自动写失败后，半小时内不重试（没网时别每分打一次）
DIARY_RETRY = {}                   # 日期 -> 上次失败的时刻
DIARY_LOG = os.path.join(ROOT, "logs", "diary.log")


def _diary_log(msg: str) -> None:
    """只记失败和它自己的事。日记正文、API Key 一个字都不进日志。"""
    try:
        os.makedirs(os.path.dirname(DIARY_LOG), exist_ok=True)
        with open(DIARY_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def generate_diary(cfg: dict, data_dir: str, date: str, src: str = "manual") -> dict:
    """写一篇并落盘。素材就是界面上那张表（build_day），不是原始账本。

    ★ 两个引擎，一条出口（2026-11-02 晚加的规则引擎）：
        diary_use_llm = false  规则拼句子（diary_rule）—— 不联网、不花钱、毫秒级
        diary_use_llm = true   调模型（diary）—— 要 Key、要网、一篇约 2 分钱
      不管走哪个，素材、长度闸门、partial 标记、存盘都只在这里做一次。
      两套规则并存的亏，这个项目已经吃过三次（见 docs/交接单.md 坑 141）。

    ★ 只发屏幕上看得见的那几行：程序名、内容、起止、时长。
      exe 全路径、titles 全集、原始 jsonl 都不出这台机器。
    """
    day = build_day(cfg, data_dir, date)
    if not day["rows"]:
        raise RuntimeError("这一天没有记录，没什么可写的")
    now = datetime.now()
    use_llm = bool(cfg.get("diary_use_llm", False))
    # 规则那档是按日期播种的，不换种子就写不出第二篇 ——
    # 「重写」点下去得到一模一样的，会像个坏掉的按钮（见坑 159）
    old = diary.load(data_dir, date)
    variant = (int(old.get("variant") or 0) + 1) if old else 0

    if use_llm:
        res = diary.call_llm(
            cfg.get("diary_api_base", ""),
            cfg.get("diary_api_key", ""),
            cfg.get("diary_model", ""),
            diary.build_messages(day),
        )
        title, body = diary.parse_reply(res["content"])
        if not body:
            raise RuntimeError("模型回了内容，但拆不出正文，再试一次")
        model = res.get("model") or cfg.get("diary_model", "")
        tokens = res.get("tokens", 0)
        engine = "llm"
    else:
        title, body = diary_rule.build(day, variant=variant)
        if not body:
            raise RuntimeError("这一天没有记录，没什么可写的")
        model = "本机规则"
        tokens = 0
        engine = "rule"

    rec = {
        "date": date,
        "title": (title or "")[:diary.MAX_TITLE],
        "text": body[:diary.MAX_CHARS],
        "at": now.strftime("%Y-%m-%d %H:%M"),
        "model": model,
        "engine": engine,
        "variant": variant,
        "src": "auto" if src == "auto" else "manual",
        # 写的时候这一天还没过完 → 第二天凌晨会被自动重写一次（见 diary_tick）
        "partial": now < dayclock.bounds(date, cfg)[1],
    }
    diary.save(data_dir, date, rec)
    _diary_log(f"{date} 写好了（{rec['src']}，{engine}，{len(rec['text'])} 字"
               + (f"，{tokens} tokens）" if tokens else "）"))
    return rec


def diary_tick(now=None) -> str:
    """定时那条路：这一天过完了、昨天还空着，就写。返回这次做了什么（给测试看）。

    ★ 关机错过点怎么办：这个函数每 60 秒问一次"该写的写了吗"，
      所以早上开机也会补上。连着一周没开机就只补最近那一整天 —— 更早的天
      要他翻到那一天自己点按钮，不能偷偷替他补七篇（那是七次扣费）。
    ★ 2026-12-10：触发条件从「00:05」改成「day_start 之后 5 分钟」。
      原来 00:05 写，可这一天要到 08:00 才结束 —— 写的时候后面还有 8 小时，
      那篇缺了零点后那一两个小时，却已经标成完整、永远不会再补（实测 20 篇
      全部少报，平均 1.25 小时）。
    """
    now = now or datetime.now()
    cfg = load_config()
    if not cfg.get("diary_auto", True):
        return "off"
    # ★ 只有调模型那一档才需要 Key。规则档不需要 —— 所以默认配置下
    #   「每天自动写」是真的会跑起来的，不是等用户填完 Key 才开始。
    if cfg.get("diary_use_llm", False) and not (cfg.get("diary_api_key") or "").strip():
        return "nokey"

    # ★ 目标不是「日历上的昨天」，是「刚刚结束的那一天」。
    #   一天从 day_start 起，所以 08:00 之前问的时候，刚结束的是前天那一个。
    y = dayclock.shift(dayclock.today(cfg, now), -1)
    end = dayclock.bounds(y, cfg)[1]
    if now < end + timedelta(minutes=DIARY_AUTO_GRACE_MIN):
        return "early"

    data_dir = os.path.join(ROOT, cfg["data_dir"])
    rec = diary.load(data_dir, y)
    # ★ 他手改过的那一篇不重写（2026-11-02 深夜）。原来只看 partial：
    #   下午写的那篇是"半天"的，第二天凌晨会补一份完整的。但如果是他自己
    #   动手改的，凌晨这一趟就变成了"偷偷把他改的字盖掉" —— 他的字优先。
    if rec and (rec.get("edited") or not rec.get("partial")):
        return "done"                      # 已经有一篇写完整天的了，不重复扣费
    if time.time() - DIARY_RETRY.get(y, 0) < DIARY_RETRY_SEC:
        return "wait"                      # 刚才失败过，等一会儿再试

    if not DIARY_LOCK.acquire(blocking=False):
        return "busy"
    try:
        generate_diary(cfg, data_dir, y, src="auto")
        DIARY_RETRY.pop(y, None)
        return "ok"
    except Exception as e:                 # noqa: BLE001 —— 定时线程不能死
        DIARY_RETRY[y] = time.time()
        _diary_log(f"{y} 自动写失败：{e}")
        return "fail"
    finally:
        DIARY_LOCK.release()


def start_diary_auto() -> None:
    """后台线程：每分钟看一眼要不要写昨天的日记。

    开销：一次 load_config（读一个几 KB 的 json）+ 一次 stat（看日记在不在）。
    """
    def loop():
        while True:
            try:
                diary_tick()
            except Exception as e:          # noqa: BLE001
                _diary_log(f"定时线程出错：{e}")
            time.sleep(60)

    threading.Thread(target=loop, name="diary-auto", daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    server_version = "TimeDiary/0.1"

    def log_message(self, fmt, *args):
        pass

    def _json(self, payload: dict, code: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, rel: str, code: int = 200, base: str = None, max_age: int = 0):
        root = os.path.realpath(base or STATIC_DIR)
        # 用 realpath + commonpath 判断，不用 startswith：
        #   startswith(".../static") 会放过 ".../staticX/东西" 这种同前缀的兄弟目录；
        #   realpath 还会把 `..` 和符号链接一起解开，normcase 抹掉 Windows 的大小写差异。
        path = os.path.realpath(os.path.join(root, rel.lstrip("/\\")))
        try:
            inside = os.path.commonpath(
                [os.path.normcase(root), os.path.normcase(path)]
            ) == os.path.normcase(root)
        except ValueError:      # 不在同一个盘符，Windows 上 commonpath 会抛
            inside = False
        if not inside or not os.path.isfile(path):
            self._json({"error": "not found"}, 404)
            return
        with open(path, "rb") as f:
            body = f.read()
        # HTML 里对脚本/样式的引用带上静态版本号。
        # 为什么：no-store 只管"不许缓存"，管不了**已经打开的页面**——
        # 页面在内存里跑的是上次加载的 app.js，改了文件它一点都不知道。
        # 带上 ?v=<最新修改时间> 之后，按一次 F5 必定拿到新版，不用跟缓存赌气。
        # 代价是每次改前端文件版本号都会变，浏览器重下一次（本地、几 KB）。
        if path.lower().endswith((".html", ".htm")):
            v = static_version()
            text = body.decode("utf-8")
            # ★ 改了静态文件之后必须能让浏览器拿到新的：`Cache-Control: no-store`
            #   只管磁盘缓存，管不了**已经打开的那个页面**（内存里的旧脚本照跑，
            #   坑 48）。所以在 index.html 里给每个脚本/样式后面补 `?v=<最新 mtime>`，
            #   文件一变 URL 就变，浏览器只能重新取。
            #   ★ 新增一个前端文件就往这个名单里加一个 —— 漏了就"改了没反应"，
            #   而且看着像代码没生效，很难查（sky.js 就这么漏过一次）。
            #   2026-11-01 晚：slots.js 也漏了（它比 sky.js 更隐蔽 —— 时段表和每段的
            #   pos 都在里面，改了位置但浏览器跑旧表，九张图纹丝不动，页面不报错）。
            for name in ("/theme.css", "/styles.css", "/app.js", "/tod.js", "/sky.js",
                         "/slots.js", "/scenery.js"):
                text = text.replace(f'"{name}"', f'"{name}?v={v}"')
            body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", MIME.get(os.path.splitext(path)[1].lower(),
                                                  "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        # 照片这类"文件名就是内容"的东西可以缓存（一天之内反复翻日历不用重下）；
        # 其余一律 no-store —— 改完必须立刻看到新的。
        self.send_header("Cache-Control",
                         f"public, max-age={max_age}" if max_age > 0 else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _events(self):
        """SSE 长连接：连上先报当前版本，之后只有文件改了才说话。

        返回时这条连接就关了，浏览器会自己重连（服务重启过也能接上）。
        """
        if not HOT_RELOAD:
            # 定稿了：304 不行、必须 204 —— 按 SSE 规范，浏览器收到 204 就
            # 不再重连，页面从此安安静静，一个请求都不会再发。
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        inbox: queue.Queue = queue.Queue(maxsize=4)
        with _subs_lock:
            _subs.add(inbox)

        def send(text: str) -> bool:
            try:
                self.wfile.write(text.encode("utf-8"))
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError):
                return False      # 页面关了或者刷新了，收摊

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")   # 万一以后套了反向代理，别攒着
            self.end_headers()

            # retry：断线后 2 秒再连（默认 3 秒）。开头的注释帧浏览器会忽略。
            if not (send("retry: 2000\n\n")
                    and send(f'data: {{"v": {static_version()}}}\n\n')):
                return

            while True:
                try:
                    v = inbox.get(timeout=HEARTBEAT)
                    if not send(f'data: {{"v": {v}}}\n\n'):
                        return
                except queue.Empty:
                    if not send(": ping\n\n"):
                        return
        finally:
            with _subs_lock:
                _subs.discard(inbox)

    def do_GET(self):
        cfg = load_config()
        data_dir = os.path.join(ROOT, cfg["data_dir"])
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)

        if route in ("/", "/index.html"):
            self._file("index.html")
            return

        if route == "/favicon.ico":
            # 浏览器总会自己来要这个图标；不给就在控制台留一条红色 404，
            # 真出错时反而看不见了。用托盘那个图标顶上。
            self._file("icon.ico", base=os.path.join(ROOT, "assets"))
            return

        if route == "/api/events":
            # 一条长连接：服务端发现样式/脚本改了就推一声，页面据此刷新。
            self._events()
            return

        if route == "/api/version":
            # 保留这一个一次性接口，只为「手里还开着旧版页面的那个标签」：
            # 旧版每 3 秒问一次，看到版本变了就刷新，刷完跑的就是上面那条长连接。
            # 新页面不再问它；将来要查当前版本，也可以直接打开这个地址看。
            # "app" 是程序版本（人看的），"v" 是前端静态文件的修改时间（缓存用的），
            # 两者不是一回事 —— 别把 v 当成版本号拿去向别人报。
            self._json({"app": read_version(), "v": static_version()})
            return

        if route == "/api/scenery":
            # 那一天的背景照片：整页一张 + 总结区两张卡各一张。
            # 第一次问会随机选好并存进 data/scenery.json，之后同一天再来问，
            # 返回的永远是那几张（见 scenery_pick）。
            day = (query.get("date") or [""])[0]
            if not is_day(day):
                self._json({"error": "date 要写成 YYYY-MM-DD"}, 400)
                return
            to_url = lambda n: ("/bgphoto/" + quote(n)) if n else ""
            name = scenery_pick(data_dir, day)
            self._json({"date": day, "name": name,
                        # url 给空字符串 = 这个文件夹里没有照片，前端退回时段背景
                        "url": to_url(name),
                        # 两张卡的图。key 和 SCENERY_SLOTS 一致
                        "cards": {s: to_url(scenery_pick(data_dir, day, s))
                                  for s in SCENERY_SLOTS}})
            return

        if route == "/api/diary":
            # 这一天的日记。没有就是 null —— 界面据此决定显示"写一篇"还是正文。
            date = (query.get("date") or [dayclock.today(load_config())])[0]
            if not is_day(date):
                self._json({"error": "date 要写成 YYYY-MM-DD"}, 400)
                return
            self._json({
                "date": date,
                "diary": diary.load(data_dir, date),
                # engine：这一篇是怎么来的，界面据此决定按钮怎么走
                #   rule —— 本机规则拼的，不联网，毫秒级，永远可用
                #   llm  —— 调模型，要 Key、要网、要花钱
                "engine": "llm" if cfg.get("diary_use_llm", False) else "rule",
                # ready = 现在能不能点按钮写。规则档永远能（不需要 Key）
                "ready": (not cfg.get("diary_use_llm", False))
                         or bool((cfg.get("diary_api_key") or "").strip()),
                "auto": bool(cfg.get("diary_auto", True)),
            })
            return

        if route == "/api/net":
            # 「按一下这个按钮就检测有没有网络」—— 检的是**模型那台机器**能不能连上。
            # 不给模型接口的主机名打 http，只做一次 TCP 连接：3 秒内出结果。
            self._json(diary.net_check(cfg.get("diary_api_base", "")))
            return

        if route == "/api/config":
            raw = load_raw()
            loaded = loaded_values()
            vals = public_values(raw)
            self._json({
                "values": vals,
                # effective：采集器手上正在用的值。界面拿它算"待生效"，不用自己记
                "effective": {k: v for k, v in loaded.items() if k in vals},
                "pending": pending_keys(raw, loaded),
                "schema": {"sections": schema.SECTIONS,
                           "groups": schema.GROUPS,
                           "fields": schema.FIELDS},
            })
            return

        if route == "/api/fill/card":
            # ① 不带 peek：托盘来取件 —— 取走即清空，一次点击只开一个窗。
            # ② 带 peek=1：页面来问「托盘取走了没有」—— 只读，不清空。
            #    ★ 页面不能直接取件：它取走之后托盘就再也收不到了，
            #      结果就是"点了、确认了、屏幕右下角什么都没有"。
            peek = bool(query.get("peek"))
            fresh = (FILL_CARD["date"]
                     and time.time() - FILL_CARD["at"] <= FILL_PENDING_TTL)
            date = FILL_CARD["date"] if fresh else ""
            if not fresh:
                FILL_CARD["date"] = ""          # 过期的顺手扫掉，别留着占位
            if date and not peek:
                FILL_CARD["date"] = ""
                FILL_CARD["took"] = time.time()
            self._json({
                "date": date,
                "pending": bool(date),
                "at": round(FILL_CARD["at"], 3),
                "took": round(FILL_CARD["took"], 3),
            })
            return

        if route == "/api/fill/pending":
            # 页面问：「刚才那条通知，是要我补哪一天？」
            # 取走不清空 —— 前端 focus 一次、轮询一次都会问，
            # 清空会让后问的那次误以为"没有"。谁该只处理一次，由前端按 at 去重。
            fresh = (FILL_PENDING["date"]
                     and time.time() - FILL_PENDING["at"] <= FILL_PENDING_TTL)
            self._json({
                "date": FILL_PENDING["date"] if fresh else "",
                "at": round(FILL_PENDING["at"], 3) if fresh else 0,
            })
            return

        if route == "/api/fill":
            # 今晚要不要提醒、还有哪几段是空的（2026-11-03 深夜，第二十三轮）。
            # ★ 空档是从 build_day 的 rows 里挖的，不是从 data/*.jsonl 挖的 ——
            #   他删掉的行、改过时间的行都得算数，否则会把"删掉的那段"当成
            #   有记录、把"改到别处的时间"当成还在这儿。
            date = (query.get("date") or [dayclock.today(load_config())])[0]
            if not is_day(date):
                self._json({"error": "date 要写成 YYYY-MM-DD"}, 400)
                return
            day = build_day(cfg, data_dir, date)
            st = fill.status(cfg, data_dir, day, date)
            name = scenery_pick(data_dir, date, "fill")
            st["photo"] = ("/bgphoto/" + quote(name)) if name else ""
            self._json(st)
            return

        if route == "/api/names":
            # 这一天还有哪几个程序的名字是英文、还没定过（2026-12-12 第六十八轮）。
            # 页面拿它画右下角那张卡：一个程序一问，改完写 overrides.json，
            # 说"以后不问"写 names/skip.json。
            cfg0 = load_config()
            data_dir0 = os.path.join(ROOT, cfg0["data_dir"])
            date = (query.get("date") or [dayclock.today(cfg0)])[0]
            if not is_day(date):
                self._json({"error": "date 要写成 YYYY-MM-DD"}, 400)
                return
            self._json(name_status(cfg0, data_dir0, date))
            return

        if route == "/api/names/pending":
            # 页面问：「刚才那条英文提醒是要改哪一天？」和 /api/fill/pending 同款：
            # 只读、不清空（前端按 at 去重），过期作废。
            fresh = (NAMES_PENDING["date"]
                     and time.time() - NAMES_PENDING["at"] <= FILL_PENDING_TTL)
            self._json({
                "date": NAMES_PENDING["date"] if fresh else "",
                "at": round(NAMES_PENDING["at"], 3) if fresh else 0,
            })
            return

        if route == "/api/english/remind":
            # 托盘每晚问一句：今天有没有英文要改、到没到点（2026-12-17）。
            cfg0 = load_config()
            data_dir0 = os.path.join(ROOT, cfg0["data_dir"])
            date = (query.get("date") or [dayclock.today(cfg0)])[0]
            if not is_day(date):
                self._json({"error": "date 要写成 YYYY-MM-DD"}, 400)
                return
            self._json(english_status(cfg0, data_dir0, date))
            return

        if route == "/api/day":
            date = (query.get("date") or [dayclock.today(load_config())])[0]
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                self._json({"error": "bad date"}, 400)
                return
            # 素材怎么算只有一处（build_day）。别的接口（写日记）也跟着它走，
            # 免得出现"表格上删掉的那行、日记里还在说"这种事。
            day = build_day(cfg, data_dir, date)
            day["prev_diary"] = prev_diary_hint(data_dir, date)
            self._json(day)
            return

        if route == "/api/month":
            ym = (query.get("ym") or [datetime.now().strftime("%Y-%m")])[0]
            has = []
            if os.path.isdir(data_dir):
                for fn in os.listdir(data_dir):
                    if fn.startswith(ym) and fn.endswith(".jsonl") and len(fn) == 16:
                        day = fn[:-6]
                        try:
                            if store.read_day(data_dir, day):
                                has.append(day)
                        except Exception:
                            pass
            self._json({"ym": ym, "has": sorted(has)})
            return

        if route == "/api/span":
            # 搜索页：一段日子的账，按程序分好。两个参数都是 YYYY-MM-DD。
            frm = (query.get("from") or [""])[0]
            to = (query.get("to") or [""])[0]
            try:
                d0 = datetime.strptime(frm, "%Y-%m-%d").date()
                d1 = datetime.strptime(to, "%Y-%m-%d").date()
            except ValueError:
                self._json({"error": "起止日期都要写成 2026-11-01 这样"}, 400)
                return
            if d1 < d0:
                d0, d1 = d1, d0            # 反着填也认，不用为这种事退回去改
            # 一次最多一年零一点：再多就是几十万条记录，页面也画不下
            if (d1 - d0).days > 400:
                d0 = d1 - timedelta(days=400)
            self._json(search_span(cfg, data_dir, d0, d1))
            return

        if route.startswith("/bgphoto/"):
            # 整页背景照片。它们不在 ui/static 里（那是前端代码的地盘），
            # 单独一条路由指到 img/背景。_file 里有 normpath + startswith 兜着，
            # ../ 之类想跳出这个文件夹的路径一律 404。
            self._file(unquote(route[len("/bgphoto/"):]), base=BG_DIR, max_age=86400)
            return

        self._file(unquote(route))


    def _origin_ok(self) -> bool:
        """只接受本页面发来的写请求。

        服务只绑 127.0.0.1，但浏览器里任何一个网页都能往这个地址发 POST（CSRF），
        它读不到返回值，却足以把你的配置改掉。所以看两个头：
          Origin  —— 必须是本服务自己
          Host    —— 必须是 127.0.0.1 / localhost（防 DNS rebinding）
        """
        origin = self.headers.get("Origin")
        host = (self.headers.get("Host") or "").lower()
        if host.split(":")[0] not in ("127.0.0.1", "localhost"):
            return False
        if origin is None:          # 非浏览器客户端（比如 curl）没有 Origin
            return True
        return origin.rstrip("/") == f"http://{host}"

    def do_POST(self):
        route = urlparse(self.path).path
        if route not in ("/api/config", "/api/restart-collector", "/api/notes",
                         "/api/edits", "/api/diary", "/api/fill", "/api/fill/pending",
                         "/api/fill/card", "/api/names", "/api/names/pending"):
            self._json({"error": "not found"}, 404)
            return
        if not self._origin_ok():
            self._json({"error": "来源不对，拒绝写入"}, 403)
            return

        if route == "/api/restart-collector":
            try:
                result = request_reload()
            except OSError as e:
                self._json({"ok": False, "error": f"写信号文件失败：{e}"}, 500)
                return
            self._json(result, 200 if result.get("ok") else 500)
            return

        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            self._json({"error": "请求体为空或过大"}, 400)
            return

        try:
            patch = json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._json({"error": "不是合法的 JSON"}, 400)
            return

        if route == "/api/fill/card":
            # 页面点了「开始补全」：请托盘把那张卡开到屏幕右下角（2026-11-06）。
            # 只收合法日期；空字符串是"撤销"（点了又反悔 / 托盘已经开过了）。
            date = str(patch.get("date") or "")
            if date and not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            FILL_CARD["date"] = date
            FILL_CARD["at"] = time.time() if date else 0.0
            self._json({"ok": True, "date": date})
            return

        if route == "/api/names":
            # 他对一个英文名答了一句（2026-12-12 第六十八轮）：
            #   save   —— 改成中文，写 names/overrides.json（这一天和以前的记录一起变）
            #   ignore —— 以后别问这个程序了，写 names/skip.json
            #   asked  —— 这张卡今天弹过了，别再自动弹（关了不等于"不改"）
            date = str(patch.get("date") or "")
            if not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            op = str(patch.get("op") or "")
            key = str(patch.get("key") or "")
            cfg = load_config()
            data_dir = os.path.join(ROOT, cfg["data_dir"])
            ndir = names_path(cfg)
            if op not in ("save", "ignore", "asked"):
                self._json({"ok": False, "error": "不知道怎么改"}, 400)
                return
            try:
                if op == "save":
                    names_mod.save_alias(ndir, key, patch.get("name"))
                    # ★ 读数据那条路（renamed）有一份按 mtime 的缓存，
                    #   置 -1 让它下一次读就重新加载 —— 否则改完名字页面还是旧的，
                    #   他会以为"没存上"再点一遍。
                    _OV_CACHE["mtime"] = -1.0
                    names_mod.patch_state(data_dir, date, saved=1)
                elif op == "ignore":
                    names_mod.ignore(ndir, key, date)
                    names_mod.patch_state(data_dir, date, ignored=1)
                else:
                    names_mod.patch_state(data_dir, date, asked=True)
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
                return
            except OSError as e:
                self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                return
            self._json({"ok": True, "names": name_status(cfg, data_dir, date)})
            return

        if route == "/api/fill/pending":
            # 托盘点通知时递过来的一句话：「他要补这一天」。
            # 只收合法的日期；空字符串是"撤销"（托盘没算出该补哪天）。
            date = str(patch.get("date") or "")
            if date and not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            FILL_PENDING["date"] = date
            FILL_PENDING["at"] = time.time() if date else 0.0
            self._json({"ok": True, "date": date})
            return

        if route == "/api/names/pending":
            # 托盘那条英文提醒被他点了、窗口本来就开着：递一句「去改哪天」。
            # 空字符串是撤销；不落盘，只等页面下一次 focus / 轮询来取。
            date = str(patch.get("date") or "")
            if date and not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            NAMES_PENDING["date"] = date
            NAMES_PENDING["at"] = time.time() if date else 0.0
            self._json({"ok": True, "date": date})
            return

        if route == "/api/diary":
            date = str(patch.get("date") or "")
            if not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            cfg = load_config()
            data_dir = os.path.join(ROOT, cfg["data_dir"])

            # 存他手改的正文（2026-11-02 深夜，用户：「对于日记……并且可以随时编辑」）。
            # ★ 只换 text，别的字段一样不改：这篇是谁写的、几点生成的、
            #   用的哪个引擎，都是这一篇的来历，改字不等于换作者。
            # ★ 顺手把 partial 抹掉：partial 的意思是"写的时候这一天还没过完，
            #   明天凌晨会补一份完整的"。他已经自己改过了，凌晨那趟就该停手
            #   （见 diary_tick 里那条 edited 判断 —— 两处都拦，防一手）。
            if str(patch.get("op") or "") == "save":
                text = diary.clean_text(patch.get("text"))
                if not text:
                    self._json({"ok": False, "error": "正文是空的，写点什么再存"}, 400)
                    return
                now = datetime.now().strftime("%Y-%m-%d %H:%M")
                rec = diary.load(data_dir, date)
                # ★ 字一个都没变 = 这不是"改过"，是"点开又点掉"。不写盘、不打 edited。
                #   打了 edited 这一篇就再也不许凌晨那趟重写（见 diary_tick），
                #   可它明明还是程序写的。前端已经拦了一道（commit 里洗干净再比），
                #   这里再拦一道：请求可以绕过界面，标签却只能由这一处盖上。
                if rec and str(rec.get("text") or "") == text:
                    self._json({"ok": True, "diary": rec})
                    return
                if not rec:      # 原来没有（理论上界面不会给这个入口），从零起一份
                    rec = {"date": date, "title": "", "at": now, "engine": "rule",
                           "model": "", "variant": 0, "src": "manual", "text": ""}
                rec["text"] = text
                rec["edited"] = True
                rec["edited_at"] = now
                rec["partial"] = False
                try:
                    diary.save(data_dir, date, rec)
                except OSError as e:
                    self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                    return
                self._json({"ok": True, "diary": diary.load(data_dir, date)})
                return

            # 现在写一篇。走模型时这是这个程序**唯一**会主动联网的地方；
            # 走规则时它一个字节都不往外发。
            today = dayclock.today(cfg)
            if date > today:
                self._json({"ok": False, "error": "这一天还没到呢"}, 400)
                return
            if cfg.get("diary_use_llm", False) and not (cfg.get("diary_api_key") or "").strip():
                self._json({"ok": False, "error": "还没填 API Key：设置 → 日记"}, 400)
                return
            if not DIARY_LOCK.acquire(blocking=False):
                self._json({"ok": False, "error": "正在写，等它写完再点"}, 409)
                return
            try:
                rec = generate_diary(cfg, data_dir, date, src="manual")
            except RuntimeError as e:
                # 人话直接给界面显示：没网、Key 错、模型名错、余额不足都在这里
                self._json({"ok": False, "error": str(e)}, 502)
                return
            except OSError as e:
                self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                return
            finally:
                DIARY_LOCK.release()
            self._json({"ok": True, "diary": rec})
            return

        if route == "/api/fill":
            # 补全提醒的状态：今天不用了 / 跳过这一段 / 补上了几段。
            # ★ 只记"哪几段跳过了、提醒关没关"，记录本身走 /api/edits（add）。
            #   两件事分开存：跳过不是一条记录，它是"这段我不想补"。
            date = str(patch.get("date") or "")
            if not is_day(date):
                self._json({"ok": False, "error": "日期不对"}, 400)
                return
            op = str(patch.get("op") or "")
            if op not in ("dismiss", "undismiss", "skip", "filled", "done"):
                self._json({"ok": False, "error": "不知道怎么改"}, 400)
                return
            gap = str(patch.get("gap") or "")
            if gap and (len(gap) > 16 or gap.count("-") != 1):
                self._json({"ok": False, "error": "空档写得不对"}, 400)
                return
            cfg = load_config()
            data_dir = os.path.join(ROOT, cfg["data_dir"])
            today = dayclock.today(cfg)
            try:
                if op == "dismiss":
                    # 「今天不用了」= 今晚别催（变量仍 0）；给过去的一天按 = 不补了（置 1）
                    fill.dismiss(data_dir, date, date < today)
                else:
                    fill.patch_state(data_dir, date, op, gap)
            except OSError as e:
                self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                return
            day = build_day(cfg, data_dir, date)
            st = fill.status(cfg, data_dir, day, date)
            # ★ 「补完 / 全跳过之后变量变 1」：空档没了就落一个 done，
            #   让磁盘上真有一个 0/1 可查（他描述的就是这个变量）。
            #   ★ 只给已经过去的日子写 —— 今天的账等今天过去再算，
            #     不然傍晚写个 1、晚上又长出空档，第二天就一句都不问（见 fill.py）。
            try:
                if fill.maybe_done(data_dir, date, st["gaps"],
                                   bool(day.get("rows")), today=today):
                    st = fill.status(cfg, data_dir, day, date)
            except OSError:
                pass
            self._json({"ok": True, "fill": st})
            return

        if route == "/api/edits":
            # 用户在表格上动过的一行：删掉（del / undel），或者改起止时间（time）。
            # 和 notes 一样只写覆盖表，原始 jsonl 一个字节都不碰（见 ui/edits.py）。
            date = str(patch.get("date") or "")
            key = str(patch.get("key") or "")
            op = str(patch.get("op") or "")
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                self._json({"error": "日期不对"}, 400)
                return
            if not key or len(key) > 64 or "\n" in key:
                self._json({"error": "不知道该改哪一行"}, 400)
                return
            data_dir = os.path.join(ROOT, load_config()["data_dir"])
            try:
                if op in ("del", "undel"):
                    edits.save(data_dir, date, key, {"del": op == "del"})
                elif op == "time":
                    start = edits.norm_hhmm(patch.get("start"))
                    end = edits.norm_hhmm(patch.get("end"))
                    if not start or not end:
                        self._json({"error": "时间要写成 09:30 这样"}, 400)
                        return
                    if not edits.span_ok(start, end):
                        # 同一天里、结束晚于开始。跨零点属于第二天的账，
                        # 真要记就分成两条（见 ui/edits.py 的 span_ok）
                        self._json({"error": "结束时间要比开始时间晚"}, 400)
                        return
                    edits.save(data_dir, date, key, {"s": start, "e": end, "t": 1})
                elif op == "add":
                    # 凭空补一条（账本里没有它）。改它的内容、改它的时间也用这个 op：
                    # 键不变，同一个键上重写一遍，等于"这条现在是这样"。
                    start = edits.norm_hhmm(patch.get("start"))
                    end = edits.norm_hhmm(patch.get("end"))
                    if not start or not end:
                        self._json({"error": "开始和结束时间都要写，像 09:30 这样"}, 400)
                        return
                    if not edits.span_ok(start, end):
                        self._json({"error": "结束时间要比开始时间晚"}, 400)
                        return
                    text = edits.clean_text(patch.get("text"))
                    if not text:
                        self._json({"error": "也写一句这段时间在干什么吧"}, 400)
                        return
                    if not edits.add(data_dir, date, key, start, end, text):
                        self._json({"error": "这一条没写进去，时间或内容不对"}, 400)
                        return
                elif op in ("merge", "unmerge"):
                    # 把一张卡片拖到另一张上面：这两行从此是同一行。
                    # key = 被拖走的那条，other = 落到的那条（也是合并后的身份）。
                    other = str(patch.get("other") or "")
                    if op == "merge":
                        if (not other or other == key or len(other) > 64
                                or "\n" in other):
                            self._json({"error": "不知道该和哪一条合并"}, 400)
                            return
                        prev = (notes.load(data_dir, date) or {}).get(other) or ""
                        if prev:
                            # 那一条本来就有一句他改过的话 —— 合并后的正文包含它，
                            # 所以先把它写成一句。不写的话，下次渲染会把这句
                            # 和组里其它几行重新拼一遍，变成「A；B；A」。
                            merged = edits.clean_text(patch.get("text")) or prev
                            edits.save(data_dir, date, key,
                                       {"join": other, "note_was": prev})
                            notes.save(data_dir, date, other, merged)
                        else:
                            edits.save(data_dir, date, key, {"join": other})
                    else:
                        cur = (edits.load(data_dir, date) or {}).get(key) or {}
                        was, prev_key = cur.get("note_was"), cur.get("join")
                        if was and prev_key:
                            notes.save(data_dir, date, prev_key, was)
                        edits.save(data_dir, date, key,
                                   {"join": "", "note_was": ""})
                else:
                    self._json({"error": "不知道怎么改"}, 400)
                    return
            except OSError as e:
                self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                return
            self._json({"ok": True})
            return

        if route == "/api/notes":
            # 用户在表格里给某一行「干了啥」补充/修改的一句话。
            # 只存这张覆盖表，原始 jsonl 一个字节都不碰（见 ui/notes.py）。
            date = str(patch.get("date") or "")
            key = str(patch.get("key") or "")
            text = str(patch.get("text") or "")
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                self._json({"error": "日期不对"}, 400)
                return
            if not key or len(key) > 64 or "\n" in key:
                self._json({"error": "不知道该改哪一行"}, 400)
                return
            data_dir = os.path.join(ROOT, load_config()["data_dir"])
            try:
                saved = notes.save(data_dir, date, key, text)
            except OSError as e:
                self._json({"ok": False, "error": f"写文件失败：{e}"}, 500)
                return
            self._json({"ok": True, "text": saved})
            return

        try:
            raw, changed = apply_patch(patch)
        except ValueError as e:
            self._json({"error": str(e)}, 400)
            return
        except OSError as e:
            self._json({"error": f"写文件失败：{e}"}, 500)
            return

        loaded = loaded_values()
        self._json({
            "values": public_values(raw),
            "changed": changed,
            "effective": {k: v for k, v in loaded.items() if k in raw},
            "pending": pending_keys(raw, loaded),
        })


def main() -> int:
    cfg = load_config()
    port = int(cfg.get("server_port", 45231))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True     # 长连接挂着的线程不挡退出
    start_watching()                # 盯着 ui/static，一改就顺着长连接通知页面
    start_diary_auto()              # 每天自动替他把刚结束那天的日记写上（没配 Key 就空转）
    print(f"界面已启动：http://127.0.0.1:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
