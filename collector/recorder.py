"""采集器：只在窗口打开/关闭的那一刻被叫醒，平时一次都不查。

★ 工作方式（2026-10-28 第三版：事件驱动）

    装一个窗口事件钩子，然后让主循环空转等消息。
    窗口出现 → 立刻建一条暂存记录，起点 = 窗口出现的那一刻（精确到毫秒）
    窗口消失 → 立刻结算：活满 60 秒就写进表格，不满就丢掉，一个字不留
    一直没窗口开关 → 一分钟也不醒一次，CPU 占用为 0

  和上一版（每 30 秒枚举一次）的区别只在「什么时候知道」，判定规则一模一样。

★ 为什么可以这样（实测数据，不是推测）

  第一轮我测得这个钩子 8 秒收 68 条噪音，结论是「不可用」—— 那是我筛错了，
  没加过滤。加上三层过滤（只要窗口本身、只要顶层、只要可见有标题）之后：

      45 秒，期间开两个窗口关两个窗口
      原始事件 153 条 → 通过过滤 8 条，全部是真事，误报 0
      单次回调最长 0.9 毫秒
      开关时间精确到毫秒（23:17:56.082 开、23:18:06.102 关）

  所以精度从「±30 秒」变成「±0.03 秒」，而 CPU 从「一天醒 2880 次」变成
  「只在开关窗口时醒」。

★ 为什么还留一根保险丝（对账）

  两个真实的漏字风险，只靠事件一定会漏：
    1. UIPI —— 普通权限的进程收不到「管理员权限程序」的窗口事件
    2. 钩子被系统静默回收（消息泵卡住时 Windows 会丢掉钩子，不报错）
  所以每 reconcile_sec（默认 300 秒）枚举一次窗口，和手上的账对一遍：
  该有的没有就补开，该关的没关就补结算。这一次枚举 0.45 毫秒，
  一天 288 次总共 0.13 秒 —— 这是保险丝，不是「检测」。

用法：
  python collector/recorder.py              一直记（正常用这个）
  python collector/recorder.py --once       只打一次快照，不写文件（排错用）
  python collector/recorder.py --min 10 --seconds 40    小参数测试
"""

import argparse
import hashlib
import io
import json
import os
import sys
import time

# 被替换掉的原始 stdout/stderr 要留个引用，否则被回收时会顺手关掉底层 fd
_ORIG_STREAMS = []
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from collector.winapi import visible_windows, idle_seconds, foreground_window, foreground_hwnd, is_fullscreen  # noqa: E402
from collector import audio  # noqa: E402
from collector.window_hook import WindowWatcher  # noqa: E402
from collector.window_filter import why_skip  # noqa: E402
from naming.resolver import NameResolver  # noqa: E402
import store.store as store  # noqa: E402
import ui.dayclock as dayclock  # noqa: E402

LOG_DIR = os.path.join(ROOT, "logs")
STOP_FILE = os.path.join(LOG_DIR, ".stop")
# 开工时实际读到的配置，写给界面看：界面拿「当前配置」和这份比，
# 才知道哪几项改了但还没生效。不写这份就只能靠界面上次加载的值当基准，
# 一刷新页面就以为没改动过。
CFG_LOADED_FILE = os.path.join(LOG_DIR, ".cfg-loaded.json")
IDLE_BEAT = 0.5   # 空转时每轮等多久（顺便响应停止信号）

# 多久主动看一眼前台窗口的标题。钩子不报「标题变了」这件事，只能自己问
# （见主循环第 3.5 步）。5 秒是「换了个视频 / 换了个文件」和「开销可忽略」
# 之间的折中：读一次标题是微秒级，一天一百多次心跳也花不到 0.1 秒 CPU。
TITLE_BEAT = 5.0

# 单实例锁的名字。Windows 命名互斥量：进程一退，系统自动释放，不会留死锁。
# ⚠ 这个名字 tray.py 里也有一份（它开跑前要先问"是不是已经有一个在记"），两边必须一致。
MUTEX_NAME = r"Local\TimeDiary.Recorder"
_mutex_handle = None    # 抢到之后要一直拿着：本进程一退出，锁自动作废


def acquire_instance(force: bool = False) -> bool:
    """抢单实例锁。抢到 True；已经有一个在跑 False。

    ★ 为什么要有（2026-10-29 真出过事）

      托盘已经在记的时候，我又手工起了一个做测试。第二个进程启动时会
      `resurrect()` 把文件里"进行中"的记录当成自己的，退出时替它封口 ——
      那天的记录结束时间被写成 15:59:56，凭空多了一段时间的错账。
      光靠"记得别起第二个"不行，人的记性不算保障。

    force=True（--force）跳过检查，调试用。跳过的那个和正在跑的会同时写，
    所以只在你明确知道自己在干什么时用。
    """
    global _mutex_handle
    if force:
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
        if handle:
            k32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex_handle = handle      # 存全局：函数返回后句柄一关，锁就没了
    return True


def _safe_console() -> None:
    """保证日志能实时看到，而且任何字符都写得出去、不会把进程写死。

    三种启动方式都要照顾：
      - pythonw 直接跑：没有控制台，sys.stdout 是 None，得自己开个文件接住
      - 被 tray.py 重定向到文件：文件本身是 UTF-8 写的，但子进程继承的是文件
        句柄，Python 会按系统编码（中文机器上就是 GBK）重新包装它。于是：
          ① 中文写进去变乱码；
          ② 遇到 GBK 里没有的字符（对勾、叉号、警告三角这类符号）直接抛
             UnicodeEncodeError，采集器当场崩掉，然后被托盘每 30 秒拉起一次、
             再崩一次。
        （2026-10-29 实测踩到这个坑：日志里每 90 秒一轮 Traceback）
      - 在 cmd 里手工跑：控制台，随便。

    ★ 所以这里统一改成 UTF-8 + errors="replace"：
      编码问题从此只会让个别字符显示成 ?，绝不可能让进程死掉。
    """
    os.makedirs(LOG_DIR, exist_ok=True)

    if sys.stdout is None or sys.stderr is None:
        f = open(os.path.join(LOG_DIR, "recorder.log"), "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = f
        if sys.stderr is None:
            sys.stderr = f
        return

    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        buf = getattr(stream, "buffer", None)
        if buf is None:
            continue          # 已经是个纯文本流了，不重复包
        try:
            _ORIG_STREAMS.append(stream)
            setattr(sys, name, io.TextIOWrapper(
                buf, encoding="utf-8", errors="replace",
                line_buffering=True, write_through=True,
            ))
        except Exception:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass


def load_config() -> dict:
    path = os.path.join(ROOT, "config", "config.json")
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return {k: v for k, v in cfg.items() if not k.startswith("_")}


def record_loaded_config(cfg: dict) -> None:
    """把这次开工读到的配置留一份，界面靠它算「有几项改了还没生效」。

    只给界面看，不影响记录。写失败也不当回事 —— 大不了界面少个提示，
    不能因为这个让采集器起不来。
    """
    try:
        tmp = CFG_LOADED_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": now_iso(), "pid": os.getpid(), "values": cfg},
                      f, ensure_ascii=False)
        os.replace(tmp, CFG_LOADED_FILE)
    except OSError:
        pass


def now_iso() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


def collect_snapshot(cfg: dict, resolver: NameResolver):
    """返回 {exe: {'title','fg','app','src','hwnds'}}，已按配置过滤。

    hwnds 留着是为了给 window_hook 的活表打底：启动时把已经开着的窗口登记进去，
    之后收到 HIDE/DESTROY 才知道关掉的是哪个程序。

    ★ 过滤统一走 window_filter.why_skip()，和事件路径共用一套标准。
      以前这里跳过整个 C:\\Windows，而 window_hook 完全不跳过 —— 同一个程序
      在两条路上结论不同，壳层窗口（搜索、开始菜单）全从事件那条路漏了进来。
    """
    picks = {}
    for w in visible_windows():
        exe = w["exe"]
        title = w["title"]
        if why_skip(exe, title, cfg):
            continue
        prev = picks.get(exe)
        if prev is None:
            picks[exe] = {
                "title": title, "fg": w["fg"], "hwnds": [w["hwnd"]],
            }
        else:
            prev["hwnds"].append(w["hwnd"])
            # 同一个程序开了好几个窗口：优先取前台的，否则取标题最长的
            if (w["fg"] and not prev["fg"]) or (
                w["fg"] == prev["fg"] and len(title) > len(prev["title"])
            ):
                prev["title"] = title
                prev["fg"] = w["fg"]

    for exe, info in picks.items():
        app, src = resolver.resolve(exe, info["title"])
        info["app"] = app
        info["src"] = src
    return picks


def span_of(session: dict, live: bool = False) -> float:
    """这条窗口"活了多久"。

    live=False（封口后用）：结束时刻 － 开始时刻，没有 end 就用「最后看见」。
        这是保守口径 —— 宁少算不多算。
    live=True（还开着、要判断有没有满门槛）：用「现在」－ 开始时刻。
        必须这样，否则你开一个窗口然后一直不动（不切前台、不开新窗口），
        last 就停在打开那一刻，永远算不满门槛，界面上也永远看不到「进行中」。
    """
    end = session.get("end")
    if end is None:
        if live:
            return max(0.0, (datetime.now() - parse_iso(session["start"])).total_seconds())
        end = session.get("last")
    if not end:
        return 0.0
    return (parse_iso(end) - parse_iso(session["start"])).total_seconds()


def make_sid(exe: str, start: str) -> str:
    """给每条记录一个固定编号。同一个程序同一次开启，重启后还能认出来是同一条。"""
    raw = f"{os.path.normcase(exe)}|{start}".encode("utf-8", "ignore")
    return hashlib.md5(raw).hexdigest()[:12]


MAX_TITLES = 20       # 一条记录最多留这么多个不同标题


def note_title(s: dict, title: str) -> bool:
    """把看到的标题记进这条记录。返回「这次是不是新的一句」。

    ★ 为什么不能只留最后一个
      一条 50 分钟的 视频网站记录，标题会跟着视频换。只存最后一个，等于
      「你看了 50 分钟，日记里只记得最后那个视频」；而很多人的习惯是
      开头先扫一眼首页、再点进正片 —— 那样一个标题都留不下。
      全部留着，展示的时候还有得挑；挑哪个是展示层的事，采集只管道道都记。

    留 20 个是权衡：够覆盖一次连续使用里的主要变化，又不至于让 jsonl 膨胀。
    满了丢最早的那个 —— 每条记录越长，越近的标题越贴近「这条记录在讲什么」。
    """
    if not title:
        return False
    fresh = title != s.get("title")
    if fresh:
        s["title"] = title            # 老字段照旧：最后一次看到的标题
    ts = s.setdefault("titles", [])
    if title not in ts:
        if len(ts) >= MAX_TITLES:
            ts.pop(0)
        ts.append(title)
        return True
    return fresh


def open_session(active: dict, exe: str, app: str, title: str, src: str, stamp: str):
    """窗口出现了。已经有一条就只是更新一下，返回 None；否则返回新记录。"""
    s = active.get(exe)
    if s is not None:
        s["last"] = stamp
        note_title(s, title)
        return None
    s = {
        "sid": make_sid(exe, stamp),
        "exe": exe,
        "app": app,
        "title": title,
        "titles": [title] if title else [],
        "start": stamp,
        "end": None,
        "last": stamp,
        "src": src,
        "promoted": False,
    }
    active[exe] = s
    return s


def close_session(active: dict, closed: list, exe: str, stamp: str, cfg: dict,
                  end: str = None, revoked: list = None):
    """窗口关掉了（或者是这个程序的最后一个窗口）。

    stamp 是"我们发现它关了"的时刻；end 是"它真正关掉"的时刻。
    正常情况下两者相同（事件驱动，误差几十毫秒）。
    只有兜底对账补结算时，end 会取「最后看见」—— 保守口径，宁可少算不多算。

    revoked：如果这条之前已经转正并写进了文件，封口后却发现真实时长不够门槛，
    就把 sid 塞进这个列表，让 flush 把它从文件里删掉。

    返回 (promoted, sealed, dropped)，只用来打日志。
    """
    s = active.pop(exe, None)
    if s is None:
        return None, None, None
    s["end"] = end or stamp          # ★ 不再用「最后一次采样」，而是真实关闭时刻
    min_dur = float(cfg.get("min_duration_sec", 60))
    real = span_of(s)

    # ★ 撤销转正（2026-10-29 修）
    #   promote_due() 转正时算的是「现在 - 开始」，它并不知道窗口是不是真的还开着。
    #   如果关闭事件丢了、对账只能用 last 封口，真实时长可能只有几秒，
    #   但这条早就写进文件了 —— 于是留下「0 秒却算数」的鬼记录。
    #   这里用真实时长重新判一次，不够就翻案。
    if s["promoted"] and real < min_dur:
        s["promoted"] = False
        if revoked is not None:
            revoked.append(s)

    promoted = None
    if not s["promoted"] and real >= min_dur:
        s["promoted"] = True
        promoted = s

    if s["promoted"]:
        closed.append(s)
        return promoted, s, None
    return promoted, None, s


def seal(active: dict, closed: list, exe: str, stamp: str, cfg: dict,
         revoked: list, verb: str = "关掉了", end: str = None) -> bool:
    """封口一条记录并打一行日志。返回是否真的动了账。"""
    promoted, sealed, dropped = close_session(
        active, closed, exe, stamp, cfg, end=end, revoked=revoked
    )
    if promoted:
        print(f"  [记] {promoted['app']}  满 {int(cfg['min_duration_sec'])} 秒，"
              f"已算数（{int(span_of(promoted))} 秒）")
    if sealed:
        sec = int(span_of(sealed))
        print(f"  - {sealed['app']}  {verb}  {stamp[11:23]}"
              f"（一共 {sec // 60} 分 {sec % 60} 秒）")
    if dropped:
        print(f"  [丢] {dropped['app']}  只待了 {int(span_of(dropped))} 秒，丢掉")
    return bool(promoted or sealed or dropped)


def promote_due(active: dict, cfg: dict):
    """还开着但已经够久的，提前转正 —— 这样界面能显示「现在正在干什么」。"""
    min_dur = float(cfg.get("min_duration_sec", 60))
    out = []
    for s in active.values():
        if not s["promoted"] and span_of(s, live=True) >= min_dur:
            s["promoted"] = True
            out.append(s)
    return out


def flush(cfg: dict, resolver: NameResolver, active: dict, closed: list,
          data_dir: str, revoked: list = None) -> None:
    """把「已转正」的记录写进当天文件。没转正的不写 —— 它们还不算数。"""
    stamp = now_iso()
    for s in active.values():
        # 还开着的，说明到这一刻都还看得见。写上可以让「进程被强杀」时
        # 重启后能接上，而不是退回到打开那一刻（最多损失一个 flush 周期）
        s["last"] = stamp

    by_day = {}
    for s in list(closed) + list(active.values()):
        if not s.get("promoted"):
            continue
        by_day.setdefault(s["start"][:10], []).append(s)
    for day, sessions in by_day.items():
        store.merge_day(data_dir, day, sessions)

    # 先写再删：撤销的那些要把文件里已经存在的那一份抹掉，顺序不能反
    if revoked:
        min_dur = int(float(cfg.get("min_duration_sec", 60)))
        by_day_rev = {}
        for s in revoked:
            by_day_rev.setdefault(s["start"][:10], []).append(s["sid"])
        for day, sids in by_day_rev.items():
            n = store.drop_sids(data_dir, day, sids)
            if n:
                print(f"  [撤] {n} 条之前提前算数的记录，真实时长不足 {min_dur} 秒，已抹掉")
        revoked.clear()

    resolver.save_unknown()


def resurrect(cfg: dict, closed: list, data_dir: str) -> None:
    """重启后接上今天的记录。

    上次已经写进文件的，全部当「已转正」—— 不能因为重启就把它们重新判一遍。
    还没封口的（end 为空，说明退出时那个程序还开着），用 last 封口。

    ★ 顺手体检：旧版本（2026-10-29 之前）的事件路径没读排除名单，文件里可能
      留着系统壳层的垃圾记录 —— 搜索框、开始菜单，用户看到会觉得
      「我根本没打开过这个窗口」。这里按现在的规则重判一遍，不该记的直接抹掉。

      放在这里而不是只靠一个清理命令，是因为「谁写这个文件谁负责清」不会出竞态：
      外部脚本删完之后，采集器下次 flush 又会把内存里的旧账写回去（这个坑踩过）。
    """
    # ★ 2026-11-07：一天从 day_start 算起，所以"今天"这一天的账会横跨两个
    #   日历文件 —— 08:00 之前的那截（凌晨）写在日历的今天，08:00 之后的
    #   写在日历的今天/明天。重启后要把这一整个逻辑日都接上：
    #   少读一个文件，凌晨那段会被当成新记录再来一遍，账就翻倍了。
    today = dayclock.today(cfg)
    days = (today, dayclock.shift(today, 1))
    rows = []
    for d in days:
        rows.extend(store.read_day(data_dir, d))

    # 清理旧垃圾时**按每条记录自己所在的文件**删，不能一股脑写回 today ——
    # 那样会把明天那个文件里凌晨那段搬到今天来（搬一次就多一份账）。
    dirty = [s for s in rows if why_skip(s.get("exe", ""), s.get("title", ""), cfg)]
    if dirty:
        removed = 0
        by_file = {}
        for s in dirty:
            if s.get("sid"):
                by_file.setdefault((s.get("start") or "")[:10], []).append(s["sid"])
        for day, sids in by_file.items():
            if day in days:
                removed += store.drop_sids(data_dir, day, sids)
        # 很老的数据没有 sid：只能整文件重写那一份
        for day in days:
            rest = [s for s in dirty
                    if not s.get("sid") and (s.get("start") or "")[:10] == day]
            if not rest:
                continue
            keys = {(s.get("start"), s.get("exe")) for s in rest}
            keep = [r for r in store.read_day(data_dir, day)
                    if (r.get("start"), r.get("exe")) not in keys]
            store.write_day(data_dir, day, keep)
            removed += len(rest)
        if removed:
            print(f"  [清] 今天有 {removed} 条系统壳层旧记录（搜索框、开始菜单这类），已删掉")

    for d in days:
        for s in store.read_day(data_dir, d):
            s["promoted"] = True
            if s.get("end") is None:
                s["end"] = s.get("last") or s["start"]
            closed.append(s)


def reconcile(cfg, resolver, active, closed, watcher, ctx) -> None:
    """兜底对账：枚举一次窗口，和手上的账对一遍。

    只在两种情况下会真的补东西（正常情况下什么都不做）：
      窗口明明开着、我们却没记  → UIPI 漏了事件，补一条
      记着在开、其实已经关了    → 钩子被回收了，补结算
    """
    snap = collect_snapshot(cfg, resolver)
    stamp = now_iso()
    fixed = 0

    # ★ 只认前台那一个。snap 里装的是「所有可见窗口」——那是下面给钩子活表
    #   用的，不能拿来逐条补记：后台挂着的浏览器、微信也会被记成「在用」。
    #   人不在的时候一个都不补：这段时间谁在前台都不算你在用。
    fg = None if ctx.get("away") else next((e for e, i in snap.items() if i["fg"]), None)

    if fg is not None:
        info = snap[fg]
        if open_session(active, fg, info["app"], info["title"], info["src"], stamp):
            fixed += 1
            print(f"  [对账] {info['app']} 在前台却没记 → 补上（{stamp[11:19]}）")

    for exe in list(active.keys()):
        if exe == fg:
            continue
        s = active.get(exe)
        # 保守：用「最后看见」当结束时间。我们不知道它到底是几点切走的，
        # 只确定那一刻还在，所以宁可少算。
        _, sealed, dropped = close_session(
            active, closed, exe, stamp, cfg, end=(s or {}).get("last"),
            revoked=ctx.get("revoked"),
        )
        if sealed or dropped:
            fixed += 1
        if sealed:
            print(f"  [对账] {s['app']} 已经不在前台 → 补结算")
        elif dropped:
            print(f"  [对账] {s['app']} 已经不在前台，但不够时长 → 丢掉")

    # 标题跟着最新快照走（浏览器换标签这类）
    for exe, info in snap.items():
        s = active.get(exe)
        if s and info["title"] and info["fg"]:
            note_title(s, info["title"])

    # 重建钩子的活表，让它和现实对齐
    watcher.reset_alive()
    for exe, info in snap.items():
        for hwnd in info["hwnds"]:
            watcher.seed(hwnd, exe, info["title"])

    if fixed:
        flush(cfg, resolver, active, closed, ctx["data_dir"], ctx.get("revoked"))
    ctx["last_reconcile"] = time.time()


def main() -> int:
    _safe_console()

    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只打一次快照")
    ap.add_argument("--seconds", type=int, default=0, help="跑多少秒后自动退出，0=一直跑")
    ap.add_argument("--min", type=int, default=None, help="临时改最短时长（秒），仅测试")
    ap.add_argument("--reconcile", type=float, default=None, help="临时改对账间隔（秒）")
    ap.add_argument("--idle", type=float, default=None,
                    help="临时改离开阈值（秒），0 = 关掉这个判断；仅测试")
    ap.add_argument("--idle-relax", type=float, default=None, dest="idle_relax",
                    help="临时改放宽档（全屏/有声时多久算离开，秒）；仅测试")
    ap.add_argument("--poll", action="store_true", help="强制走轮询兜底（测降级路径用）")
    ap.add_argument("--force", action="store_true",
                    help="跳过单实例锁强启（调试用；同时跑两个会写出重复记录）")
    args = ap.parse_args()

    cfg = load_config()
    if args.min is not None:
        cfg["min_duration_sec"] = args.min
    reconcile_sec = float(
        args.reconcile if args.reconcile is not None else cfg.get("reconcile_sec", 300)
    )
    # 多久没动算人不在。0 = 关掉这个判断（人在不在都照记）
    idle_limit = float(
        args.idle if args.idle is not None else (cfg.get("idle_timeout_sec", 180) or 0)
    )
    # 放宽档：全屏、或前台程序正在出声时，用这个更高的门槛（默认 30 分钟）。
    # 比基础档还小就没意义了，直接压平。
    idle_relax = float(
        args.idle_relax if args.idle_relax is not None
        else (cfg.get("idle_relax_sec", 1800) or 0)
    )
    if idle_relax < idle_limit:
        idle_relax = idle_limit
    resolver = NameResolver(os.path.join(ROOT, cfg["names_dir"]))

    if args.once:
        snap = collect_snapshot(cfg, resolver)
        print(f"当前会被记录的程序：{len(snap)} 个\n")
        for exe, info in snap.items():
            mark = "*" if info["fg"] else " "
            print(f"{mark} {info['app']:<16} [{info['src']}]  {info['title'][:36]}")
        return 0

    data_dir = os.path.join(ROOT, cfg["data_dir"])
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)

    # 抢锁要在动文件之前：resurrect() 会改写"进行中"的记录，
    # 两个进程同时做就是错账的开始。
    if not acquire_instance(args.force):
        print("[!] 已经有一个采集器在记了，这一个不启动（没写任何东西）")
        print("    想看旧的那个是谁：任务管理器里找 recorder.py；")
        print("    确实要同时跑两个（调试）：python collector/recorder.py --force")
        return 3

    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)

    # 参数覆盖（--min / --reconcile）也算进"实际生效的值"，界面才不会一直报待生效
    record_loaded_config(cfg)

    active = {}
    closed = []
    revoked = []        # 先转正、后发现有诈的记录，封口时要从文件里抹掉
    resurrect(cfg, closed, data_dir)

    watcher = WindowWatcher(cfg)
    installed = watcher.install()
    poll_fallback = bool(args.poll) or not installed
    if not installed:
        # 极罕见（user32 异常），但不能因此完全停摆：退回「定期枚举」的老办法，
        # 精度差一点，但至少还在记。
        reconcile_sec = 60
        print("[!] 窗口钩子装不上，退回轮询模式：每 60 秒枚举一次窗口")
    elif args.poll:
        if reconcile_sec <= 0:
            reconcile_sec = 60
        print("按 --poll 参数强制走轮询模式（测试降级路径用）")

    # 钩子不会补发「已经存在的窗口」，所以启动时先把它们登记进活表。
    # 但**只把前台那个记成"正在用"**：其余几个只是开着，你并没有在看它们，
    # 等真的切过去了再开始记（否则一开机就把微信、浏览器、文件夹全记上）。
    snap = collect_snapshot(cfg, resolver)
    stamp = now_iso()
    for exe, info in snap.items():
        if info["fg"]:
            open_session(active, exe, info["app"], info["title"], info["src"], stamp)
        for hwnd in info["hwnds"]:
            watcher.seed(hwnd, exe, info["title"])

    started = time.time()
    cpu_started = time.process_time()   # 用来算这个进程一共吃了多少 CPU
    ctx = {"data_dir": data_dir, "last_reconcile": time.time(), "revoked": revoked,
           "away": False,      # away = 人不在（键盘鼠标都停了）。这一状态归主循环维护
           "last_title": 0.0,  # 上一次看窗口标题的时刻（见主循环第 3.5 步）
           "relaxed": None}    # 这轮走的哪一档门槛（越过基础门槛时判一次，之后沿用）

    print(f"[{now_iso()}] 采集启动（{'轮询兜底' if poll_fallback else '事件驱动'}）")
    print(f"  现在开着 {len(snap)} 个窗口程序，只有前台那个已经在账上（其余等切过去才记）")
    if poll_fallback:
        print(f"  采集方式：轮询兜底，每 {reconcile_sec:g} 秒枚举一次（时间误差 ±{reconcile_sec:g} 秒）")
    else:
        print("  采集方式：窗口事件驱动，平时一次都不查，只在开关那一刻被叫醒（精度毫秒）")
    print(f"  记录门槛：活满 {cfg['min_duration_sec']} 秒才记，不足的直接丢掉")
    if idle_limit > 0:
        print(f"  离开判定：键盘鼠标停 {idle_limit:g} 秒就当人不在，停止记录")
        if idle_relax > idle_limit:
            print(f"    全屏、或前台程序正在出声 → 门槛放到 {idle_relax:g} 秒")
            print("    " + audio.describe())
        else:
            print("    放宽档和基础档一样，全屏/有声都不额外放宽")
    else:
        print("  离开判定：已关闭（人走开也照记）")
    print(f"  兜底对账：每 {reconcile_sec:g} 秒一次（防提权窗口漏事件）")

    beats = 0
    try:
        while True:
            # 1) 等事件。有事件就立刻返回，没事件就安静等到超时
            if poll_fallback:
                time.sleep(IDLE_BEAT)      # 没有钩子，队列永远不会来东西
            else:
                watcher.pump(IDLE_BEAT)
            events = watcher.take()

            # 2) 处理事件
            changed = False
            for kind, exe, title in events:
                tstamp = now_iso()
                if kind == "close":
                    # 同一程序还有别的窗口活着？那只是关了一个窗口，不算结束
                    still = exe in watcher.snapshot_alive().values()
                    if still:
                        s = active.get(exe)
                        if s:
                            s["last"] = tstamp
                        continue
                    promoted, sealed, dropped = close_session(
                        active, closed, exe, tstamp, cfg, revoked=revoked
                    )
                    if promoted:
                        print(f"  [记] {promoted['app']}  满 {int(cfg['min_duration_sec'])} 秒，"
                              f"已算数（{int(span_of(promoted))} 秒）")
                    if sealed:
                        print(f"  - {sealed['app']}  关掉了  {tstamp[11:23]}"
                              f"（一共 {int(span_of(sealed)/60)} 分 {int(span_of(sealed))%60} 秒）")
                    if dropped:
                        print(f"  [丢] {dropped['app']}  只待了 {int(span_of(dropped))} 秒，丢掉")
                    changed = True
                else:
                    # 人不在的时候，程序自己弹个窗、抢了焦点，都不算「你在用」。
                    # （这种窗口要是记上，回来一看全是没见过的程序。）
                    if ctx["away"]:
                        continue
                    # open / focus：视线落到这个窗口上了
                    #
                    # ★ 一条铁律：同一时刻只允许一条记录在账上。
                    #   你同一时刻只能看一个窗口，所以切走的那个必须当场封口。
                    #   以前这里没有封口，切走的窗口会一直挂在 active 里，
                    #   promote_due 拿「现在 - 开始」一算就把它转正 ——
                    #   于是浏览器/微信在后台开一整天，也被算成「用了一整天」。
                    #   10-29 就是这样堆出 38 小时的（真实跨度 12.8 小时）。
                    app, src = resolver.resolve(exe, title)
                    for other in [k for k in active if k != exe]:
                        if seal(active, closed, other, tstamp, cfg, revoked, verb="切走了"):
                            changed = True

                    s = active.get(exe)
                    if s is None:
                        s = open_session(active, exe, app, title, src, tstamp)
                        print(f"  + {app}  出现了  {tstamp[11:23]}")
                        changed = True
                    elif title and title != s["title"]:
                        note_title(s, title)
                        s["last"] = tstamp
                        changed = True
                    else:
                        s["last"] = tstamp

            # 3) 人还在不在：键盘鼠标停了够久 = 人走开了，这段时间不该记
            #
            #   ★ 判据问的是 Windows 自己（GetLastInputInfo），不挂钩子、不看按了什么键。
            #   ★ 边界取「最后一次动手那一刻」，不是「发现的那一刻」：
            #     停满 3 分钟才判出来，这 3 分钟里人早就不在了，不能算进在用的时间。
            if idle_limit > 0:
                idle = idle_seconds()
                if idle < idle_limit:
                    # 手一动就清零：下一次越过门槛时重新判该走哪一档
                    ctx["relaxed"] = None
                if ctx["away"]:
                    if idle < idle_limit:
                        # 回来了，把现在真正在看的那个窗口重新记上
                        ctx["away"] = False
                        changed = True
                        stamp = now_iso()
                        _, exe, title = foreground_window()
                        if exe and not why_skip(exe, title, cfg):
                            app, src = resolver.resolve(exe, title)
                            open_session(active, exe, app, title, src, stamp)
                            print(f"  ▶ 你回来了  {stamp[11:23]}  接着记 {app}")
                        else:
                            print(f"  ▶ 你回来了  {stamp[11:23]}  等下一次开窗口")
                elif idle >= idle_limit:
                    # 门槛分两档，走哪一档看前台现在像不像「人在看/在听」：
                    #   ① 全屏 —— 用手柄玩、全屏看片，手不动是常态
                    #   ② 这个程序正在出声 —— 窗口化看视频、听歌、语音、开会
                    # 满足任一条就放到放宽档（默认 30 分钟），否则还是基础档（默认 3 分钟）。
                    # 放宽而不是取消：「全屏/有声挂着人跑去吃饭」也真会发生，
                    # 一点不管就会把几小时记成在玩。
                    #
                    # ★ 只在刚越过基础门槛那一刻判一次，之后沿用这个结果。
                    #   一次音频查询要 30 毫秒（要枚举全部音频会话），人走开这半小时里
                    #   每 0.5 秒重判一次就是白烧几秒 CPU，而答案不可能变。
                    if ctx["relaxed"] is None:
                        limit, why = idle_limit, ""
                        if idle_relax > idle_limit:
                            if is_fullscreen(foreground_hwnd()):
                                limit, why = idle_relax, "全屏"
                            else:
                                _, fg_exe, _ = foreground_window()
                                if fg_exe and audio.playing(fg_exe):
                                    limit, why = idle_relax, "在放声音"
                        ctx["relaxed"] = {"limit": limit, "why": why}
                    limit = ctx["relaxed"]["limit"]
                    why = ctx["relaxed"]["why"]

                    if idle < limit:
                        pass          # 还没到这一档的门槛，继续照常记
                    else:
                        ctx["away"] = True
                        changed = True
                        stamp = now_iso()
                        cut = datetime.fromtimestamp(time.time() - idle).isoformat(
                            timespec="milliseconds")
                        n = 0
                        for exe in list(active.keys()):
                            s = active[exe]
                            # 封口时刻不能早于这条记录的开头，否则会算出负时长
                            end = cut if cut > s["start"] else s["start"]
                            if seal(active, closed, exe, end, cfg, revoked,
                                    verb="你走开了", end=end):
                                n += 1
                        gap = f"{idle:.0f} 秒" if idle < 90 else f"{idle / 60:.0f} 分钟"
                        lim_txt = f"{limit:.0f} 秒" if limit < 90 else f"{limit / 60:g} 分钟"
                        tag = f" · {why}，门槛 {lim_txt}" if why else ""
                        print(f"  ⏸ 停了 {gap}没动，当你离开了"
                              f"（{cut[11:23]} 起停记"
                              f"{'，结了 ' + str(n) + ' 条' if n else ''}{tag}）")

            # 3.5) 标题跟一下。
            #   ★ 钩子只报「窗口出现 / 隐藏 / 销毁」，**不报「标题变了」**。
            #     视频网站换一个视频、编辑器换一个文件、豆包换一个对话，都只改标题，
            #     不产生任何事件。不主动看一眼的话，这条 50 分钟的记录里就只剩下
            #     开头那一刻的标题 —— 往往是首页，等于没记内容。
            #   5 秒一次：GetForegroundWindow + GetWindowText 是微秒级，
            #   一天多花不到 0.1 秒 CPU。
            #   ★ 这里**不置 changed**：标题连续变化会让当天文件每 5 秒被整体重写一次。
            #     第 6 步每 60 秒的定期刷新已经能兜住，丢也最多丢一分钟的标题。
            if not ctx["away"] and time.time() - ctx["last_title"] >= TITLE_BEAT:
                ctx["last_title"] = time.time()
                _, title_exe, title_text = foreground_window()
                s = active.get(title_exe) if title_exe else None
                if s:
                    note_title(s, title_text)

            # 4) 有没有满了门槛、该提前转正的
            promoted = promote_due(active, cfg)
            for s in promoted:
                print(f"  [记] {s['app']}  满 {int(cfg['min_duration_sec'])} 秒，开始算数")
                changed = True

            # 5) 保险丝：定期对账（设 0 = 关掉这根保险丝）
            if reconcile_sec > 0 and time.time() - ctx["last_reconcile"] >= reconcile_sec:
                reconcile(cfg, resolver, active, closed, watcher, ctx)

            # 6) 写盘：状态变了立刻写；没变化时只在「有进行中的记录」时才刷新进度，
            #    而且 60 秒一次就够（界面上的「进行中」时长是用开始时间和当前时间算的，
            #    不依赖这个 last）。空闲时不写盘、不吵硬盘。
            beats += 1
            if changed or (beats % 120 == 0 and any(s.get("promoted") for s in active.values())):
                flush(cfg, resolver, active, closed, data_dir, revoked)

            # 7) 退出条件
            if os.path.exists(STOP_FILE):
                print("收到停止信号，收尾中…")
                break
            if args.seconds and time.time() - started >= args.seconds:
                break
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，收尾中…")
    finally:
        watcher.uninstall()
        # 退出时还开着的：按「最后一次看见」封口，不用现在的时间。
        # 没转正的（活不到 min_duration）直接丢，flush 会跳过它们。
        stamp_end = now_iso()
        for session in active.values():
            session["end"] = session["last"] or stamp_end
        closed.extend(active.values())
        flush(cfg, resolver, {}, closed, data_dir, revoked)
        kept = sum(1 for s in closed if s.get("promoted"))
        print(f"[{now_iso()}] 已保存 {kept} 条。文件在 {data_dir}")
        lived = max(0.001, time.time() - started)
        used = time.process_time() - cpu_started
        print(f"  本次存活 {lived:.0f} 秒，吃了 {used:.2f} 秒 CPU"
              f"（{used / lived * 100:.3f}%，其中大部分花在开关窗口的那一刻）")
        print(f"  钩子统计：原始 {watcher.raw} 条，有效 {watcher.valid} 条，"
              f"拦掉 {watcher.dropped} 条（其中 {watcher.skipped} 条是系统壳层），"
              f"单次回调最长 {watcher.max_cost_ms:.2f} 毫秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
