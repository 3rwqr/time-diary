"""统计时间里的空档：晚上提醒一次，把没记上的那几段补成记录。

用户原话（2026-11-03 深夜，第二十三轮）：
    「用户可以设置每天的统计时间，就是非睡觉时间，然后每天在晚上 11:30 的时候
      右下角出现一个提示……点一下就自动打开一个时间标签，会自动计算好统计时间中
      没有记录的时间……并且加一个跳过按钮，可以跳过这个标签进入下一个时间标签」

这里只管两件事，别的什么都不管：
    ① **哪几段是空的** —— 统计时间里，把所有记录盖住的部分挖掉，剩下就是空档。
       记录已经从 build_day 走过一遍（删掉的、改过时间的、补过的都在里面），
       所以这里看到的和表格上看到的是同一份账。
    ② **今天提醒过没有 / 跳过哪几段** —— 存在 data/fill/<日期>.json。

★ 为什么不从 data/*.jsonl 直接算：那张账本里还有他删掉的行、改过时间的行。
  拿账本算会把"删掉的那段"当成有记录、把"改到别处的时间"当成还在这儿。
  build_day 出来的 rows 才是他眼睛里那张表，空档必须和它对得上。

★ 空档只认**统计时间之内**。他睡觉那段时间本来就不该有记录，报出来全是噪音。
  统计时间默认 08:00 – 00:00（见 config 的 day_start / day_end）。

ActivityWatch 有 AFK 段、Toggl 有 idle 提示，但都没有"端上来一段一段让你补"
这一步（DailyBee 有"回来时问一句刚才去哪了"，是同一个念头的即时版）。
这一段是自己写的：按窗口挖空档、按日期记账、一次只端一段。
"""

import json
import os
from datetime import datetime

import ui.dayclock as dayclock  # "今天是哪天"只许一处（见 dayclock 的说明）
import ui.edits as edits       # HH:MM 的解析只许一处（见 edits.norm_hhmm）

DAY_MIN = 24 * 60              # 一天的分钟数
DEFAULT_START = "08:00"
DEFAULT_END = "00:00"          # 00:00 = 到午夜，不是"零分钟"
DEFAULT_REMIND = "23:30"
DEFAULT_GAP_MIN = 10           # 短于这么久的不值得补，也不值得提醒
STATE_DIR = "fill"             # data/fill/<日期>.json


# ---------------- 统计时间 ----------------

def window(cfg: dict):
    """统计时间 → (开始分钟, 结束分钟, 开始文本, 结束文本)。

    ★ 这一项管的是「空档找到几点为止」，不是「这一天有多长」。
      2026-11-07 起，一天的**账**是 day_start → 次日 day_start（见 ui/dayclock.py），
      但空档只在「统计时间」里找：夜里 00:45 到早上 08:00 那是睡觉，
      不该被当成"漏记"端上来让他补。所以结束填 00:00 仍然是"到午夜为止"。

    ★ 结束填 00:00 读作"到午夜"，不是"零分钟" —— 这是这一行最容易写错的地方：
      按字面算，08:00–00:00 会变成一段负长度的区间。
    ★ 结束早于开始（填歪了）时退回"到午夜"，不抛异常：一条设置填错，
      不该让整页的补全功能都打不开。
    """
    s = edits.norm_hhmm(cfg.get("day_start")) or DEFAULT_START
    e = edits.norm_hhmm(cfg.get("day_end")) or DEFAULT_END
    a, b = edits.to_min(s), edits.to_min(e)
    if b == 0:
        b = DAY_MIN
    if b <= a:
        b = DAY_MIN
    return a, b, s, ("24:00" if b == DAY_MIN and e == "00:00" else e)


def span(cfg: dict):
    """空档在这 1440 分钟里的哪一段：返回 (下界, 上界)，都是**相对起床钟点**的分钟。

    08:00–00:00 这种配置 → (0, 960)：只找"起床到午夜"这 16 小时。
    ★ 为什么换算：行里的钟点是墙上时间（21:00），而这一天从 08:00 算起。
      减掉 480，"第 0 分钟"就是 08:00，凌晨 00:40 是第 1000 分钟。
    """
    a, b, _, _ = window(cfg)
    n = max(1, min(DAY_MIN, b - a))
    return 0, n


def remind_min(cfg: dict) -> int:
    """每天几点提醒（分钟）。填歪了退回 23:30，不抛异常。"""
    t = edits.norm_hhmm(cfg.get("fill_time"))
    if not t or t == "24:00":
        t = DEFAULT_REMIND
    return edits.to_min(t)


def min_gap_sec(cfg: dict) -> int:
    try:
        n = int(cfg.get("fill_min_gap", DEFAULT_GAP_MIN) or DEFAULT_GAP_MIN)
    except (TypeError, ValueError):
        n = DEFAULT_GAP_MIN
    return max(1, min(DAY_MIN, n)) * 60


# ---------------- 空档 ----------------

def key(gap: dict) -> str:
    """一段空档的身份：`08:00-09:10`。跳过、记账都用它。"""
    return f"{gap.get('start', '')}-{gap.get('end', '')}"


def gaps(rows, start_min: int, end_min: int, min_sec: int,
         now_min=None, skipped=(), shift: int = 0):
    """统计时间里没被任何记录盖住的那几段。

    rows 是 build_day 的 rows（已经过删除 / 改时间 / 补记）。每条只用 start/end，
    `sec` 不参与 —— 时段行（「边A边B」）的 sec 是各段相加，但它的 start–end
    是真实跨度，挖空档要用跨度。

    now_min 只给"今天"用：还没到的钟点不算空档（现在 15:00，20:00 那段不是"漏记"）。
    ★ shift（2026-11-07）：行里的钟点是**墙上时间**，而这一天从 day_start 算起。
      shift = day_start 的分钟数，减掉它就把 08:00 变成"第 0 分钟"、
      凌晨 00:40 变成"第 1000 分钟"（08:00 起算的第 16 小时 40 分）。
      输出仍然换回墙上时间，跳过记录里的 key 才不会对不上。
    """
    lo = max(0, int(start_min))
    hi = min(DAY_MIN, int(end_min))
    if now_min is not None:
        hi = min(hi, int(now_min))
    if hi <= lo:
        return []

    def rel(hhmm):
        """墙上钟点 → "这一天里的第几分钟"。凌晨那截会绕到后面去。"""
        m = edits.to_min(hhmm) - int(shift)
        return m + DAY_MIN if m < 0 else m

    spans = []
    for r in rows or []:
        hs = edits.norm_hhmm(r.get("start"))
        if not hs:
            continue
        a = rel(hs)
        he = edits.norm_hhmm(r.get("end"))
        # 进行中的那条另一头还没封口：算到这一段的上界（今天就是"现在"），
        # 否则会从它开始一直报到此刻，空档凭空少掉一截。
        b = rel(he) if he else hi
        if b < a:
            b += DAY_MIN            # 22:00 → 00:40 这种：结束绕到了前一天
        a, b = max(a, lo), min(b, hi)
        if b > a:
            spans.append((a, b))
    spans.sort()

    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    out = []
    cur = lo
    for a, b in merged:
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if cur < hi:
        out.append((cur, hi))

    skip = {str(x) for x in (skipped or ())}
    res = []
    for a, b in out:
        if (b - a) * 60 < min_sec:
            continue
        def wall(m):
            """相对分钟 → 墙上钟点。正好一整天保留 24:00（老约定，别改成 00:00）。"""
            if m == DAY_MIN:
                return "24:00"
            m %= DAY_MIN
            return "%02d:%02d" % (m // 60, m % 60)

        g = {"start": wall(a + shift), "end": wall(b + shift),
             "sec": (b - a) * 60}
        if key(g) in skip:
            continue
        res.append(g)
    return res


# ---------------- 记账（哪天提醒过、跳过哪几段） ----------------

def state_path(data_dir: str, date: str) -> str:
    return os.path.join(data_dir, STATE_DIR, f"{date}.json")


def load_state(data_dir: str, date: str) -> dict:
    """读某天的补全状态。没有 / 坏了 = 什么都没发生（不拦着人补记）。"""
    try:
        with open(state_path(data_dir, date), encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(obj, dict):
        return {}
    out = {}
    if obj.get("dismissed"):
        out["dismissed"] = True
    # ★ 「这一天算不算处理过了」—— 用户 2026-11-06 要的那个变量：
    #   默认 0（没补），补完 / 明说"不补了"之后置 1。
    #   第二天开机只看这一个值，不再猜"弹没弹过"。
    if obj.get("done"):
        out["done"] = True
    try:
        out["filled"] = max(0, int(obj.get("filled") or 0))
    except (TypeError, ValueError):
        out["filled"] = 0
    sk = obj.get("skipped")
    if isinstance(sk, list):
        out["skipped"] = [str(x) for x in sk if isinstance(x, str)][-200:]
    return out


def save_state(data_dir: str, date: str, st: dict) -> dict:
    """整张表落盘（先写 .tmp 再替换，写到一半断电不会留下半个文件）。"""
    p = state_path(data_dir, date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    body = {}
    if st.get("dismissed"):
        body["dismissed"] = 1
    if st.get("done"):
        body["done"] = 1
    if st.get("filled"):
        body["filled"] = int(st["filled"])
    if st.get("skipped"):
        body["skipped"] = list(st["skipped"])[-200:]
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)
    return st


def patch_state(data_dir: str, date: str, op: str, gap: str = "") -> dict:
    """改一下某天的状态：dismiss / undismiss / skip / filled。

    ★ skip 记的是**那一段的钟点**，不是序号：下次重算空档时按钟点对，
      序号会因为期间多了一条记录而整体挪位（跳过的变成没跳过的）。
    """
    st = load_state(data_dir, date)
    st.setdefault("skipped", [])
    if op == "dismiss":
        st["dismissed"] = True
    elif op == "undismiss":
        st.pop("dismissed", None)
        st.pop("done", None)      # 「还是补吧」：连"结清"一起撤销
    elif op == "done":
        st["done"] = True
    elif op == "skip" and gap:
        if gap not in st["skipped"]:
            st["skipped"].append(gap)
    elif op == "filled":
        st["filled"] = int(st.get("filled") or 0) + 1
        if gap and gap in st["skipped"]:
            st["skipped"].remove(gap)
    return save_state(data_dir, date, st)


def dismiss(data_dir: str, date: str, is_past: bool) -> dict:
    """按「不用了」。两种意思，看那一天是不是已经过去了。

    - **今天**：今晚别再催我 —— 只写 dismissed，变量还是 0，
      明天开机照样算欠账（他 2026-11-06 定的规则：没补就是没补）。
    - **过去的一天**：这段我不打算补了 —— 顺手把变量置 1，
      不然每天早上都为同一天再弹一次，那就成骚扰了。
    """
    st = patch_state(data_dir, date, "dismiss")
    if is_past:
        st = patch_state(data_dir, date, "done")
    return st


def maybe_done(data_dir: str, date: str, gaps: list, has_rows: bool,
               today: str = "") -> bool:
    """空档一段不剩了 → 把这一天的变量置 1。返回这次有没有改动。

    补完最后一段、或者把剩下的都「跳过」，都走这里 ——
    用户要的是"补完之后变量为 1"，那就得真的落一个 1 在磁盘上，
    不能靠"反正空档没了自然不提醒"糊过去（那样变量永远是 0，看不清状态）。

    ★ **只给已经过去的日子写 1**。今天补完就写 1 会出这个漏洞：
      傍晚 20:00 补完 → 写 1 → 之后又用电脑到 23:00 长出新的空档 →
      第二天开机看到 1，一句都不问，可晚上那几段确实空着。
      今天的账等今天过去再算：空档没了自然不提醒，用不着这个标记。
    """
    if not has_rows or gaps:
        return False
    if date >= (today or dayclock.today({})):
        return False
    if load_state(data_dir, date).get("done"):
        return False
    patch_state(data_dir, date, "done")
    return True


# ---------------- 一份完整的状态（给接口用） ----------------

def status(cfg: dict, data_dir: str, day: dict, date: str, now=None) -> dict:
    """这一天现在该不该提醒、还有哪几段是空的。

    day 是 server.build_day() 的返回值（只取 rows）。
    now 只在测试里传；平时用本机当前时间。
    """
    now = now or datetime.now()
    # ★ 2026-11-07：今天/现在都改成"这一天里的第几分钟"（0 = 起床钟点）。
    #   凌晨 00:30 不会因为跨了零点就跑到第二天去 —— 那还是昨天这一天。
    today = dayclock.today(cfg, now)
    now_min = dayclock.min_of_day(now, cfg)

    a, b, s_txt, e_txt = window(cfg)
    shift = a                       # 行里是墙上钟点，减掉它才是"第几分钟"
    lo, hi = span(cfg)
    st = load_state(data_dir, date)
    enabled = bool(cfg.get("fill_enabled", True))
    # 提醒钟点也换成"第几分钟"：23:30 → 930。填得比起床钟点还早（比如 07:00）
    # 那就当成"一起床就提醒"，夹到 0，不能变成负数让条件永远不成立。
    rm = remind_min(cfg) - shift
    if rm < 0:
        rm = 0

    if date > today:
        # 未来的日子没有"漏记"可言
        gs = []
    elif date == today:
        gs = gaps(day.get("rows") or [], lo, hi, min_gap_sec(cfg),
                  now_min=now_min, skipped=st.get("skipped") or (), shift=shift)
    else:
        gs = gaps(day.get("rows") or [], lo, hi, min_gap_sec(cfg),
                  skipped=st.get("skipped") or (), shift=shift)

    due = (enabled and date == today and not st.get("dismissed")
           and now_min >= rm and bool(gs))

    # 欠账：这一天已经过去了，可它还是"没补完"。
    #
    # ★ 2026-11-06 用户重定的规则：**每天一个变量，默认 0（没补），
    #   补完 / 明说「不补了」之后置 1**；第二天开机只看这个 0/1，
    #   是 0 就立刻弹。所以这里不再看 dismissed ——
    #   「今天不用了」只压**当晚**那一次，不等于这一天结清了。
    #   （11-05 就是这么被吞掉的：`{"dismissed":1}`，7 段空档摆着，
    #     第二天开机一声没吭，用户 11-06 中午报的就是这个。）
    #
    # ★ 昨天**一条记录都没有**就不算欠账：那是整天没开机，把一整天端上来
    #   他也没法补（根本不记得那天）。
    missed = (enabled and date < today and not st.get("done")
              and bool(gs) and bool(day.get("rows")))

    return {
        "date": date,
        "enabled": enabled,
        "due": bool(due),
        "missed": bool(missed),
        "remind": "%02d:%02d" % (((rm + shift) % DAY_MIN) // 60,
                                 ((rm + shift) % DAY_MIN) % 60),
        "window": {"start": s_txt, "end": e_txt},
        "min_gap_min": min_gap_sec(cfg) // 60,
        "gaps": gs,
        "filled": int(st.get("filled") or 0),
        "dismissed": bool(st.get("dismissed")),
        "done": bool(st.get("done")),
        "skipped": list(st.get("skipped") or []),
    }
