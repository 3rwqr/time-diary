"""把一天的时间记录写成一篇日记 —— 不调模型，全靠规则。

★ 为什么有这条路（2026-11-02 用户第二次追问）
  第一版只做了「调模型」：填 Key、联网、一篇 2 分钱。
  他问「除了用链接 api 来写日记还有别的可以免费的方式来写吗」，
  再问「不用大模型，还有别的方法吗」。
  于是他不要模型了。这条路就是答案：这台机器自己拼，不联网、不花钱、
  不把这天干了什么发给任何人。

★ 它和 diary.py 的分工
    diary.py          调模型（build_messages / call_llm / parse_reply）
    diary_rule.py     拼句子（build）—— 不 import 网络、不 import diary
    diary_phrases.py  句子本身（只放句子，不放逻辑）
  三个都只干一件事：给出 (标题, 正文)。存盘、长度闸门、partial 标记
  全在 server.generate_diary 里，一份，不分叉。

★ 句子为什么搬到 diary_phrases.py（2026-11-03 他的要求）
  原话「我希望句式更加多样，你可以专门做个文件来存放这些句式」。
  之前四十来句和切段、清洗混在一个文件里，加一句得在一百多行代码里找位置。
  现在：想加句子 → 只改 diary_phrases.py；想改逻辑 → 只改这里。互不打扰。

★ 它能做到什么、做不到什么（写清楚，免得以后指望它）
  能：准确（每个数字都来自记录）、顺畅（有时间词、有连接词）、
      有节奏（不是逐条罗列，是挑重的那几件说）、秒出（毫秒级）。
  不能：它不知道你**为什么**在弄那个东西。日志里只有「用WorkBuddy」，
        没有「那个报错折腾了我一下午」。这类句子只有模型或者你自己能写。
        所以真正的人味靠 day["summary"]（他自己写的那句），见 build() 末尾。

★ 一个隐藏依赖（改坏了这条路会立刻退化）
  它吃的是 build_day 给的 app 字段，而那些字段本来就是人话短语
  （"在视频网站看"、"玩单机游戏"、"刷短视频"），是 ui/naming 那套规则挣来的。
  哪天命名规则变成 "chrome.exe"，这里会写出「上午用chrome.exe」这种东西。

★ 确定性：同一天永远写出同一篇（random.Random(date) 播种）。
  不是缺陷 —— 翻回昨天看一眼，那篇不该变个样。
"""

import random
from datetime import datetime

try:                                    # 正常：ui.diary_rule 这样被 import
    from . import diary_phrases as PH
except ImportError:                     # 直接在 ui/ 里跑、或测试把 ui 挂到 sys.path
    import diary_phrases as PH          # noqa: F401

POOL = PH.P

# ---------------------------------------------------------------- 小工具

CN = "零一二三四五六七八九十"

# 这些词开头的活动是"动宾短语"，能跟在「一直」后面，不能塞进「泡在…里」
VERB = ("玩", "看", "刷", "用", "写", "听", "弄", "改", "做", "开", "查", "翻", "学", "聊",
        # 这几个开头的短语自己就带介词/连词（"在视频网站看"），
        # 前面再加「在」会变成「在在视频网站看」。当成动宾短语处理就对了。
        "在", "边", "顺", "同")


def pool(key: str, *fallback) -> list:
    """取一个句式池。池子被删空/改名了就退回兜底那一句。

    ★ 为什么要兜底：日记是凌晨自动写的，写不出来就整天没有。
      少一句好过整篇崩 —— 但兜底只有一句，写完测试会亮红（见【九】）。
    """
    got = POOL.get(key)
    got = [s for s in got if isinstance(s, str) and s.strip()] if got else []
    if got:
        return got
    return list(fallback) or ["{top}，{dur}"]


def say_it(pattern: str, **slots) -> str:
    """把槽位填进句式。缺槽位就原样返回句式，不抛异常。

    ★ 为什么不裸 format：少写一个 {top} 的键就会 KeyError，而这一句
      只是整篇里的一句，犯不上让整天的日记写不出来。

    ★ 为什么最后要清一次「在在」：{top} 本身就可能是「在视频网站看」，
      句式里再带个「都在」，就拼出「都在在视频网站看」这种病句。
      中文里没有「在在」这个词，全局替换是安全的（测试【五】盯着）。
    """
    try:
        s = pattern.format(**slots)
    except (KeyError, IndexError, ValueError):
        s = pattern
    while "在在" in s:
        s = s.replace("在在", "在")
    return s


def _cn(n: int) -> str:
    if n <= 10:
        return CN[n]
    if n < 20:
        return "十" + CN[n - 10]
    return "二十"


def stime(s: str) -> str:
    """11:25 -> 上午十一点半。

    ★ 一定要模糊。写出「15:06」的那一行，整篇立刻像机器导出的报表。
      人写日记只会说"下午三点多"。
    """
    try:
        h, m = int(s[:2]), int(s[3:5])
    except (ValueError, TypeError, IndexError):
        return "后来"
    # ★ 24:00 是跨天切分留下的当天终点（见 _sessions_for_day），不是"晚上十二点"。
    #   照着 formula 走会输出「晚上十二点刚过」，读起来像第二天刚开头。
    if h == 24:
        return "半夜"
    # ★ 两点的「两」：中文说「凌晨两点」「早上两点」，「凌晨二点」是照着数字念的。
    if h < 6:
        pre, w = "凌晨", ("十二" if h == 0 else ("两" if h == 2 else _cn(h)))
    elif h < 9:
        pre, w = "早上", ("两" if h == 2 else _cn(h))
    elif h < 12:
        pre, w = "上午", ("两" if h == 2 else _cn(h))
    elif h == 12:
        pre, w = "中午", "十二"
    elif h < 19:
        # ★ 17:30 起改口叫「傍晚」，和上面 SLOTS 里那段对齐。
        #   不齐的话同一篇会写出「傍晚那阵重新坐下…下午六点半就没再动了」，
        #   读起来像两段时间（2026-11-05 在 10-30 那篇里撞见）。
        pre = "傍晚" if (h * 60 + m) >= 1050 else "下午"
        # 「下午二点」不是人话，是「下午两点」
        w = "两" if h == 14 else _cn(h - 12)
    else:
        pre, w = "晚上", ("两" if h == 14 else _cn(h - 12))
    # 人报钟点也是分档的：刚过 / 多 / 半 / 四十 / 五十。
    # 「八点四十」是正常人说的话，「八点零六分」才是机器。
    if m < 12:
        return f"{pre}{w}点刚过"
    if m < 20:
        tail = "多"
    elif m < 40:
        tail = "半"
    else:
        tail = "四十" if m < 50 else "五十"
    return f"{pre}{w}点{tail}"


def adur(sec) -> str:
    """13260 秒 -> 三个多小时。同样不许精确。"""
    m = round((float(sec or 0)) / 60)
    if m < 6:
        return "几分钟"
    if m < 16:
        return "十来分钟"
    if m < 26:
        return "二十来分钟"
    if m < 42:
        return "半个多小时"
    if m < 56:
        return "快一个钟头"
    if m < 76:
        return "一个多小时"
    if m < 100:
        return "一个半钟头"
    if m < 145:
        return "两个多小时"
    if m < 200:
        return "三个多小时"
    return f"{_cn(m // 60)}个多小时"


def to_min(s) -> int:
    try:
        return int(s[:2]) * 60 + int(s[3:5])
    except (ValueError, TypeError, IndexError):
        return None


# ★ 2026-12-10 加的这一组：一天是从 day_start（默认 08:00）起的，
#   所以「00:02」是这一天的第 962 分钟，不是第 2 分钟。
#   以前排序、切段、判时段全用 to_min，零点后的那截就被排到最前面，
#   还被 slot_of 认成「前一夜」提到开场 —— 12-09 那篇开头就是
#   「这一截是从前一天晚上接过来的」，可它其实是这一天的收尾。
DAY_MIN = 24 * 60
DEFAULT_SMIN = 480


def _dk(v, smin: int = DEFAULT_SMIN):
    """HH:MM -> 这一天的第几分钟（0 = day_start，1440 = 次日 day_start）。"""
    m = to_min(v)
    if m is None:
        return None
    return (m - smin) % DAY_MIN


def dk_of(r: dict, smin: int = DEFAULT_SMIN):
    """一行的起点（day-clock 分钟）。有 segs 就用它，没有就拿 start 换算。"""
    segs = r.get("segs") or []
    if segs:
        return segs[0][0]
    return _dk(r.get("start"), smin)


def dk_end(r: dict, smin: int = DEFAULT_SMIN):
    segs = r.get("segs") or []
    if segs:
        return segs[-1][1]
    a = dk_of(r, smin)
    b = _dk(r.get("end"), smin)
    # 跨午夜的行 end 会比 start 小（23:50 → 00:10），那不是负数跨度
    if b is not None and a is not None and b < a:
        b += DAY_MIN
    return b if b is not None else a


def slot_dk(r: dict, smin: int = DEFAULT_SMIN) -> str:
    """按「这一天里的第几分钟」判时段。

    ★ 和 slot_of 的区别只有一处：过了午夜的（day-clock >= 1440 - smin）
      算「深夜」，不算「前一夜」。这一天是从 08:00 起的，00:02 只可能是
      这一天的尾巴；真正的「前一夜」根本不会出现在这一天里。
    """
    a = dk_of(r, smin)
    if a is not None and a >= DAY_MIN - smin:
        return "late"
    return slot_of(r.get("start"))


def split_app(name: str) -> list:
    """「用Edge上网、豆包」「边用WorkBuddy边刷短视频」-> 拆成几个动作。

    ★ 拆分后如果冒出个光秃秃的名词（「豆包」），直接扔掉：
      「后一半豆包」不是句子。宁可不提，也别写病句。

    ★ 每级分隔符都要拆到底。absorb_small 合并两段时用「；」连起来，
      而拼进去的每一段自己又可能带「，」
      （「用WorkBuddy，顺带在Snipaste上截Snipper；在Edge上看星空游戏站，顺手开着视频网站」）。
      只按第一个命中的分隔符拆一次的话，剩下的半句会被 clean_app 截成
      **「用WorkBuddy，顺带…」**这种残句 —— 2026-11-05 在 11-03 那篇里实测到。
    """
    name = (name or "").strip()
    if not name:
        return []
    parts = [name]
    for seps in (("；", ";"), ("、",), ("，", ",")):
        out = []
        for x in parts:
            hit = next((s for s in seps if s in x), None)
            if hit:
                out.extend([y.strip() for y in x.split(hit) if y.strip()])
            else:
                out.append(x)
        parts = out
    parts = [x for i, x in enumerate(parts)
             if i == 0 or is_verb(x) or len(x) > 4] or [name]
    if len(parts) == 1 and parts[0].startswith("边") and "边" in parts[0][1:]:
        i = parts[0].index("边", 1)
        return [parts[0][1:i], parts[0][i + 1:]]
    return parts


def clean_app(a: str) -> str:
    """app 里常混进网页标题：「在视频网站看[中配]天国拯救2：游戏…」

    只留动作那半截。截断截在书名号中间的话，干脆把书名号去掉 ——
    「在视频网站看《燕云」这种残句比不写还难看。
    """
    a = (a or "").strip()
    # 括号里多半是标题/备注。位置不在开头、前面还留着动作（>=3 字）时，
    # 直接把括号往后全砍掉 ——「在视频网站看[中配]天国拯救2」要的是「在视频网站看」。
    for l, r in (("[", "]"), ("【", "】"), ("（", "）"), ("(", ")")):
        if l in a and r in a[a.index(l):] and a.index(l) >= 3:
            a = a[:a.index(l)]
            break
    for cut in ("：", " - ", "｜", "|"):
        if cut in a:
            a = a.split(cut)[0]
    a = a.strip()
    if len(a) > 16:
        a = a[:16]
        while a and (a[-1].isascii() and a[-1].isalnum()):
            a = a[:-1]                      # 切在 ChatGPT 中间了，往前退到词头
        while a and a[-1] in "的是在和与了个不也都就还又，、。 　":
            a = a[:-1]
        a = (a.strip() or a[:16]) + "…"
    for l, r in (("《", "》"), ("「", "」")):
        if a.count(l) != a.count(r):
            a = a.replace(l, "").replace(r, "")
    return a


def is_verb(a: str) -> bool:
    """「玩单机游戏」能接在「一直」后面；「工作」才是能放进「泡在…里」的名词。"""
    return (a or "").startswith(VERB)


def is_sentence(a: str) -> bool:
    """这段文字像一句话，不像一个活动名。

    ★ 为什么要这个判断（2026-11-05 实测）：他给自己写的手记
      「9点起床，上午上分布式存储」会进到 app 那一栏。套进 main_n 的
      「一直在{top}」就拼出**「一直在9点起床上」** —— 病句。
      手记是他自己写的原话，只能原样说出来，不能往模板里塞。
    ★ 判据是标点而不是长度：活动名里不会有逗号句号（「用WorkBuddy」
      「在视频网站看三国杀」都没有），有标点的基本就是他在叙述。
    """
    if not a or len(a) < 6:
        return False
    return any(ch in a for ch in "，,。；;！？!?")


def agg_of(rows: list) -> list:
    """把一堆行按「活动」累加时长，从大到小。

    ★ 手记（manual）整句算一项，**不拆也不截**。
      他写的是「9点起床，上午上分布式存储」这种一整句话。
      按逗号拆开就剩「9点起床」和「上午上分布式存储」两个半截，
      套进「一直在{top}」会变成**「一直在9点起床上」**——
      2026-11-05 实测出现的病句，根子在这里。
    """
    agg = {}
    for r in rows:
        sec = r.get("sec") or 0
        if r.get("manual"):
            one = (r.get("app") or "").strip()
            if one:
                agg[one] = agg.get(one, 0) + sec
            continue
        for one in split_app(r.get("app")):
            one = clean_app(one)
            if one:
                agg[one] = agg.get(one, 0) + sec
    return sorted(agg.items(), key=lambda kv: -kv[1])


def pick_detail(d: str, n: int = 14) -> str:
    """网页标题 -> 能塞进句子的短引用。

    ★ 截断不许切在功能词上：「大模型推理引擎vLLM 是什…」的「是什」比不写还难看。
      所以截完往回啃掉末尾的虚字，再补省略号。
    """
    d = (d or "").strip().strip("《》")
    if len(d) < 4:
        return ""
    for cut in ("——", " - ", "｜", "|", "！", "?", "？", "：", "["):
        if cut in d:
            d = d.split(cut)[0]
    d = d.strip("【】[]（）() ")
    cut = len(d) > n
    d = d[:n]
    if cut:
        while d and d[-1] in "的是在和与了个不也都就还又，、。 　":
            d = d[:-1]
        d = d.strip() + "…"
    if d.count("《") != d.count("》"):
        d = d.replace("《", "").replace("》", "")
    return d


def pick(rnd, used: set, key: str, options: list) -> str:
    """同一篇里同一个句式只用一次。

    ★ 连用三次「占了一个多小时，其余时间…」，整篇立刻露馅。
      这条是原型第一版最明显的问题，不是凭感觉加的。
    ★ 池子里的句子从 3 条涨到 8–12 条之后，重复的概率降了，
      但这条规矩不能撤：一天里有四五段，全靠它保证不撞句子。
    """
    pool_ = [o for i, o in enumerate(options) if (key, i) not in used]
    if not pool_:
        pool_ = options
    got = pool_[rnd.randrange(len(pool_))]
    used.add((key, options.index(got)))
    return got


def day_seq(date: str, variant: int = 0) -> int:
    """这一天在句式池里的"站位"：一年中的第几天 + 重写次数。

    ★ 为什么不用随机：随机抽会让连续两天撞同一句（池子 6 句，撞的概率一半）。
      按第几天轮转，昨天和今天必然落在相邻的两句上 —— 翻着看才像不同日子。
    ★ 同一天同一个 variant 永远同一个数，所以「翻回昨天那篇不会变样」。
    """
    try:
        n = datetime.strptime(date, "%Y-%m-%d").toordinal()
    except (ValueError, TypeError):
        n = 0
    return n + variant * 11


def pick_day(used: set, key: str, options: list, seq: int) -> str:
    """按"第几天"轮转着取，已经用过就顺延下一条。

    ★ 和 pick() 的区别：pick() 是随机抽（适合一段里怎么说），
      这个是按日子轮转（适合开头、收尾、标题这种"每天的招牌"）。
      开头句天天撞，整本翻下来就像同一个模子。
    """
    n = len(options)
    if not n:
        return ""
    start = seq % n
    for k in range(n):
        i = (start + k) % n
        if (key, i) not in used:
            used.add((key, i))
            return options[i]
    return options[start]


# ---------------------------------------------------------------- 时段

# 一天切成几段，每段有自己的开口方式。
#
# ★ 分界线抄的是气象局那套时间用语（早晨 5-8、上午 8-11、中午 11-13、
#   下午 13-17、傍晚 17-20、夜间 20-次日 8），只动了一处：
#   **08:00 之前整块算「前一夜」**，因为这一天本来就是从 day_start 算起的。
#   用户的原话：「00:00 的时间是我前一天熬夜的时间」—— 凌晨那截不是今天开张。
#
# ★ 为什么不再报钟点：用户要「按一天有啥时间段来连接语句」。
#   人回忆一天是分段的（早上/下午/晚上），不是按分钟。
#   「下午一直在用WorkBuddy」比「下午两点半那阵一直在用WorkBuddy」更像人话。
SLOTS = (
    # key       起(分)  止(分)   叫什么
    ("night",      0,   480, "前一夜"),    # 00:00-07:59 前一天的尾巴
    ("early",    480,   540, "早上"),      # 08:00-08:59
    ("morning",  540,   690, "上午"),      # 09:00-11:29
    ("noon",     690,   810, "中午"),      # 11:30-13:29
    ("after",    810,  1050, "下午"),      # 13:30-17:29
    ("dusk",    1050,  1140, "傍晚"),      # 17:30-18:59
    ("even",    1140,  1380, "晚上"),      # 19:00-22:59
    ("late",    1380,  1440, "深夜"),      # 23:00-23:59
)

SLOT_NAME = {k: n for k, _, _, n in SLOTS}
SLOT_ORDER = [k for k, _, _, _ in SLOTS]


def slot_of(hhmm) -> str:
    """14:10 -> "after"。认不出来就当早上（总得落在某一段里）。"""
    m = to_min(hhmm)
    if m is None:
        return "early"
    for key, a, b, _ in SLOTS:
        if a <= m < b:
            return key
    return "late"


def lead_of(rnd, used: set, hhmm) -> str:
    """时段开口：「一下午」「天擦黑」「吃过午饭」。直接接动词，不带逗号。

    ★ 传进来的是原始钟点（"14:10"），不是 stime() 的结果。
      以前传「下午两点刚过」，现在传「下午」这一档 —— 见上面 SLOTS 的说明。
    ★ 凌晨那一档要再按钟点挑词：00:20 说「后半夜」、06:30 说「凌晨」，
      都是一眼能看出的错（用户 2026-11-05 要求「用凌晨的语句拼」）。
    """
    if not hhmm:
        return ""
    key = slot_of(hhmm)
    name = "slot_" + key
    if key == "night":
        m = to_min(hhmm) or 0
        name += "0" if m < 180 else ("1" if m < 360 else "2")
    return pick(rnd, used, name, pool(name, ""))


# ---------------------------------------------------------------- 切段

def blocks(rows: list, gap: int = 50, smin: int = DEFAULT_SMIN) -> list:
    """把一行行记录切成「几段」。

    ★ 按空档切，不按整点切：隔了 50 分钟以上没记录，说明人离开了电脑，
      那是另一段。按「上午/下午」切会把他凌晨两点到中午的一段活切成两半。
    ★ 一段跨度太大要再切（见下面的二次切分）：6 个小时挤成一句「挺杂的」，
      等于什么都没说，这是原型最难看的一版。
    ★ 2026-12-10 加两条：
      ① 排序、空档都改用「这一天的第几分钟」。原来 00:02 小于 08:00，
         零点后的那截被排到最前面；改成 day-clock 之后它就落在最后。
      ② 一块只归一个时段（`slot`）。14:33 起的那块原来能一路包到 18:12 的
         晚饭，开口写「下半天」—— 晚饭被算成下午。现在跨过 17:30 就断开。
    """
    raw, cur = [], None
    # ★ 先按时间排一遍。切段是「拿这一行和上一段比空档」，输入一旦乱序，
    #   算法会算出负的空档、把所有东西并成一段（2026-11-05 加测试时实测：
    #   09:00 / 14:00 / 21:00 乱序传进来，最后成了一整段）。build_day 给的
    #   rows 本来就有序，但改过时间的行（edits）不保证 —— 兜一下不吃亏。
    rows = sorted(rows, key=lambda r: dk_of(r, smin) if dk_of(r, smin) is not None else 0)
    for r in rows:
        a = dk_of(r, smin)
        if a is None:
            continue
        b = dk_end(r, smin) or a
        key = slot_dk(r, smin)
        if cur and a - cur["end"] <= gap and key == cur["slot"]:
            cur["rows"].append(r)
            cur["end"] = max(cur["end"], b)
        else:
            cur = {"rows": [r], "start": a, "end": b, "slot": key}
            raw.append(cur)

    out = []
    for blk in raw:
        if blk["end"] - blk["start"] <= 120:
            out.append(blk)
            continue
        cur, run, prev = None, 0, None
        for r in blk["rows"]:
            app = r.get("app") or ""
            if cur and run >= 75 * 60 and app != prev:
                out.append(cur)
                cur, run = None, 0
            if cur is None:
                cur = {"rows": [], "start": dk_of(r, smin),
                       "end": dk_end(r, smin) or dk_of(r, smin),
                       "slot": blk.get("slot")}
            cur["rows"].append(r)
            cur["end"] = max(cur["end"], dk_end(r, smin) or dk_of(r, smin))
            run += r.get("sec") or 0
            prev = app
        if cur and cur["rows"]:
            out.append(cur)

    for b in out:
        b["sec"] = sum((r.get("sec") or 0) for r in b["rows"])
        b["note"] = next(((r.get("note") or "").strip() for r in b["rows"]
                          if (r.get("note") or "").strip()), "")
        b["agg"] = agg_of(b["rows"])
        b["n"] = len(b["rows"])
        b["first"] = b["rows"][0].get("start") or ""
        b["detail"] = next(((r.get("detail") or "").strip() for r in b["rows"]
                            if (r.get("detail") or "").strip()), "")
    return sorted(out, key=lambda x: x["start"])


def merge_by_slot(bs: list, smin: int = DEFAULT_SMIN) -> list:
    """把同一个时段的几段并成一段，按时间排好。

    ★ 为什么并：下午 13:37-15:00 和 15:20-18:35 在两段里，分开说就是
      两句「下午…」，读起来像复读。并成一句「一下午…」才是人讲一天的说法。
    ★ 合并后要重算 agg / note / detail —— blocks() 算的是那一段的，
      并起来之后主角可能变了（下午前半段在写代码、后半段在打游戏）。
    ★ 2026-12-10：时段用 blocks() 已经算好的 slot（day-clock 那把尺），
      不再拿 b["first"] 重新猜。猜的那次会把 00:02 的收尾认成「前一夜」。
    """
    groups, order = {}, []
    for b in bs:
        key = b.get("slot")
        if not key:
            key = (slot_dk(b["rows"][0], smin) if b.get("rows")
                   else slot_of(b.get("first", "")))
        if key not in groups:
            groups[key] = {"slot": key, "rows": [], "start": b["start"],
                           "end": b["end"], "first": b["first"], "sec": 0}
            order.append(key)
        g = groups[key]
        g["rows"].extend(b["rows"])
        g["sec"] += b["sec"]
        g["end"] = max(g["end"], b["end"])

    out = []
    for key in order:
        g = groups[key]
        g["agg"] = agg_of(g["rows"])
        g["n"] = len(g["rows"])
        g["note"] = next(((r.get("note") or "").strip() for r in g["rows"]
                          if (r.get("note") or "").strip()), "")
        g["detail"] = next(((r.get("detail") or "").strip() for r in g["rows"]
                            if (r.get("detail") or "").strip()), "")
        out.append(g)
    return sorted(out, key=lambda x: x["start"])


# ---------------------------------------------------------------- 一段一句话

def order_of(b: dict) -> list:
    """这一段里的事，**按发生先后**排一遍（不是按时长）。

    ★ 为什么要另排一份：agg 是按时长从大到小，说「以谁为主」得用它；
      但只有两件事、时长相当时，按其一说就成了「X 花掉半小时，中间还 Y」——
      实际是先 Y 后 X（2026-11-05 那篇凌晨段就是这么反的）。
      讲先后的时候必须以时钟为准，agg 帮不上忙。
    """
    out = []
    for r in b.get("rows") or []:
        # 和 agg_of 一个规矩：手记是整句话，不拆（拆了会出「先9点起床」）。
        raw = [r.get("app") or ""] if r.get("manual") else split_app(r.get("app"))
        for one in raw:
            one = clean_app(one)
            if one and one not in out:
                out.append(one)
    return out


def say(b: dict, rnd, used: set, with_time: bool = True,
        order_by_time: bool = False) -> str:
    if not b["agg"]:
        return ""
    lead = lead_of(rnd, used, b["first"]) if with_time else ""

    def wrap(body: str) -> str:
        # ★ 2026-12-10：开口词和句子里撞词就不说开口词。
        #   12-07 那句「午饭刚过吃午饭和games分掉了这段时间」——
        #   同一个词在一句里出现两遍，读着像口吃。
        if lead and any(w in body for w in ("午饭", "晚饭", "早饭", "起床")):
            lead_w = lead
            if any(w in lead_w and w in body for w in ("午饭", "晚饭", "早饭", "起床")):
                return body
        return lead + body if lead else body

    top, top_sec = b["agg"][0]
    share = top_sec / b["sec"] if b["sec"] else 0
    others = [k for k, _ in b["agg"][1:]]
    det = pick_detail(b["detail"])
    # ★ 2026-12-10：内容和主角不是同一件事时，不许挂在他身上。
    #   12-08 的傍晚那块，21 分钟 games 的「塔防游戏」被挂到了
    #   「吃饭洗澡某个窗口标题」后面 —— 写出「洗澡时屏幕上挂着塔防游戏」。
    if det:
        _has = [r for r in (b.get("rows") or []) if (r.get("detail") or "").strip()]
        if _has and clean_app(_has[0].get("app") or "") != top:
            det = ""

    # 他自己改写过的那句 —— 那是人话，一个字都不改。
    # 但要先看它在这段里占多大：一段 1.5 小时、note 只盖住 5 分钟，
    # 拿它当整段说出来就是撒谎（原型第一版真犯过）。
    if b["note"]:
        note_sec = next(((r.get("sec") or 0) for r in b["rows"]
                         if (r.get("note") or "").strip()), 0)
        ratio = note_sec / max(1, b["sec"])
        if len(b["note"]) >= 6 and ratio >= 0.5:
            return wrap(b["note"])
        if len(b["note"]) >= 6 and ratio >= 0.3:
            return wrap(say_it(pick(rnd, used, "note_wrap", pool("note_wrap")),
                               note=b["note"]))
        if b["sec"] < 15 * 60:
            return wrap(say_it(pick(rnd, used, "note_small", pool("note_small")),
                               note=b["note"], t=adur(note_sec)))
        # 盖得太少、段又长：不吭声，让它跟着下面的活动一起说

    # 他写的是一整句话（不是活动名）：原样说，别往模板里塞。
    #   「一直在9点起床上」就是塞进去的下场。
    if is_sentence(top) and share >= 0.5:
        return wrap(top)

    # 很杂：换得多、没有一件事占大头
    if b["n"] >= 6 and share < 0.5:
        kinds = "、".join([top] + others[:2])
        return wrap(say_it(pick(rnd, used, "messy", pool("messy")), others=kinds))

    # ★ 2026-12-10：手记（「吃晚饭」「复习，找到顶号的人了」）虽然短，
    #   但它是**他自己写的一件事**，不是「视频网站」「游戏」这种能装进框里的名词。
    #   套进「整段都泡在{top}里」就成了「整段都泡在吃晚饭里」。
    #   是把 {top} 塞进「…里 / …上」的框，手记一律不进。
    top_manual = any((r.get("manual") and top in (r.get("app") or ""))
                     for r in (b.get("rows") or []))

    # 一件事占了七成以上、而且够长 —— 这段的主心骨
    if share >= 0.7 and top_sec >= 45 * 60:
        if det and rnd.random() < 0.4:
            cands = pool("main_det")
            # 「games，内容是「…」」这种：{top} 是光秃秃的名词时，
            # 引不出一个句子，只在前面加个动词的说法才成立。
            if not is_verb(top):
                cands = [p for p in cands if not p.startswith("{top}，")] or cands
            return wrap(say_it(pick(rnd, used, "main_det", cands),
                               top=top, det=det))
        if is_verb(top):
            return wrap(say_it(pick(rnd, used, "main_v", pool("main_v")), top=top))
        cands = pool("main_n")
        if top_manual:
            cands = [p for p in cands if "{top}里" not in p and "{top}上" not in p] or cands
        return wrap(say_it(pick(rnd, used, "main_n", cands), top=top))

    # 两件事分掉
    if others and top_sec >= 8 * 60:
        # ★ 讲先后的段（凌晨那截）先按时间说：时长谁是第一不重要，
        #   重要的是「先玩肉鸽游戏、后来才在视频网站看」。用 agg 的次序会反。
        if order_by_time:
            seq = order_of(b)
            if len(seq) >= 2:
                return wrap(say_it(pick(rnd, used, "two_seq", pool("two_seq")),
                                   first=seq[0], next=seq[1], t=adur(b["sec"])))
        # ★ 2026-12-10：{other} 是个纯名词（games / steam / Photos）时，
        #   「中间还{other}」「也{other}」这种句式接不上 —— 会写出
        #   「中间还games」。这几条先剔掉，剩下的都是「其余时间是{other}」
        #   这类名词也能站的写法。
        cands = pool("two")
        if not is_verb(others[0]):
            cands = [p for p in cands
                     if "还{other}" not in p and "也{other}" not in p] or cands
        # ★ 2026-12-10：这块里最大的那件不到一半，就不许用「占了大头 / 大半 /
        #   零碎 / 只占一点 / 搭着做 / 为主 / 顺带」这类量词。
        #   12-07 的下午本来 28% 是games，却写成「占了大头，在视频网站看是零碎」。
        if share < 0.5:
            _big = ("大头", "大半", "零碎", "只占一点", "搭着做",
                    "主体", "为主", "大部分", "顺带", "插空")
            cands = [p for p in cands if not any(w in p for w in _big)] or cands
        # 另一半也不许被说小：它自己占到两成以上，就不是「零碎 / 顺带」。
        o_sec = next((v for k, v in b["agg"][1:] if k == others[0]), 0)
        if b["sec"] and o_sec / b["sec"] >= 0.2:
            _small = ("零碎", "只占一点", "搭着做", "顺带", "插空")
            cands = [p for p in cands if not any(w in p for w in _small)] or cands
        # 「以用WorkBuddy为主」这种：动词短语前面别加「以…为主」；
        # 「用WorkBuddy用了…」也一样，动词已经在名字里了。
        if is_verb(top):
            cands = [p for p in cands if "以{top}" not in p] or cands
        if top.startswith("用"):
            cands = [p for p in cands if "{top}用了" not in p] or cands
        return wrap(say_it(pick(rnd, used, "two", cands),
                           top=top, other=others[0], t=adur(top_sec)))

    if is_verb(top):
        cands = pool("single_v")
        # 「凌晨二十来分钟在视频网站看」：开口词 + 以时长开头的句式，读起来像
        # 「凌晨二十分钟」。有开口词时，别用时长打头的句子。
        if lead:
            cands = [p for p in cands if not p.startswith("{dur}")] or cands
        return wrap(say_it(pick(rnd, used, "single_v", cands),
                           top=top, dur=adur(b["sec"])))
    cands = pool("single_n")
    if lead:
        cands = [p for p in cands if not p.startswith("{dur}")] or cands
    return wrap(say_it(pick(rnd, used, "single_n", cands),
                       top=top, dur=adur(b["sec"])))


# ---------------------------------------------------------------- 整篇

def build(day: dict, variant: int = 0) -> tuple:
    """一天 -> (标题, 正文)。正文不截断，长度闸门在 server.generate_diary 里。

    ★ variant：第几版。0 = 第一次写。「重写」按钮每点一次 +1，换个说法。
      不点它就永远是 0 —— 翻回三天前看一眼，那篇不会变个样。
    """
    rows = [r for r in (day.get("rows") or []) if r.get("start")]
    if not rows:
        return "", "今天没有留下记录。"

    date = day.get("date") or ""
    rnd = random.Random(f"{date}#{variant}")   # 同一天、同一版 = 永远同一篇
    seq = day_seq(date, variant)               # 开头/收尾/标题按日子轮转
    used = set()
    smin = day.get("day_start") or DEFAULT_SMIN
    bs = blocks(rows, smin=smin)
    total = day.get("total") or 0

    # ★ 按时段说，不再"只挑最重的四段"（2026-11-05，用户第三十二轮）。
    #   挑四段的写法会整段整段地漏：11-05 那篇从 00:00 直接跳到 12:10，
    #   中间五个钟头一个字没提，读起来像断了。现在改成一天里有几个时段
    #   有记录就说几句，按时间先后排。
    # ★ 2026-12-10：night 用 blocks 算好的 slot。以前拿 b["first"] 重判，
    #   00:02 的那截（其实是这一天收尾）被判成「前一夜」提到开场去了。
    night_bs = [b for b in bs if (b.get("slot") or slot_of(b["first"])) == "night"]
    main_bs = [b for b in bs if (b.get("slot") or slot_of(b["first"])) != "night"]

    night_b = None
    if not main_bs:
        # 整天只有凌晨那截（睡到中午才起、只弄了一会儿又躺下）：都算进来，别丢
        keep = merge_by_slot(bs, smin)
        head_key = "head_night"
    else:
        keep = merge_by_slot(main_bs, smin)
        # ★ 前一晚那截不是今天的开头。用户原话：
        #   「我凌晨都在玩电脑当成了第二天，00:00 的时间是我前一天熬夜的时间」
        #   所以它单独一句、接在开场后面，并且不接时段引导语（开场已经交代过了）。
        night_b = merge_by_slot(night_bs, smin)[0] if night_bs else None
        if night_b:
            head_key = "head_night"
        else:
            h0 = (to_min(keep[0]["first"]) or 0) // 60
            if h0 < 9:
                head_key = "head_early"
            elif h0 < 12:
                head_key = "head_morning"
            elif h0 < 14:
                head_key = "head_noon"
            elif h0 < 18:
                head_key = "head_afternoon"
            else:
                head_key = "head_late"
    # 前一夜那截放最前面；它不接时段引导语，开场那句已经说了「前一晚」
    all_bs = ([night_b] if night_b else []) + keep
    last = all_bs[-1]["rows"][-1]
    hn = ((to_min(last.get("end")) or to_min(all_bs[-1]["first"])) or 0) // 60

    # ★ 开场句要跟凌晨那截的**实际收尾**对得上（2026-11-05）。
    #   head_night 池里有几句写的是「拖到了后半夜」「干到后半夜才断」——
    #   可 00:42 就关电脑的那天，这么写就是编。没过三点就不许用这几句。
    head_pool = pool(head_key)
    if head_key == "head_night" and all_bs:
        nend = all_bs[0]["end"]      # 分钟数，merge_by_slot 算好的
        if nend and nend < 180:
            head_pool = [s for s in head_pool if "后半夜" not in s] or head_pool
    head = pick_day(used, head_key, head_pool, seq)

    sents, pos, no_time = [], {}, set()
    seen = {}                       # 同一件事在这一篇里出现过几次
    nth_of = []                     # 这一段是它的第几次（1 = 头一回）
    # ★ 头一段是「零点后」那截时，要给它一个「凌晨 / 后半夜」的说法
    #   （2026-11-05 用户：「用凌晨的语句拼一下」）。
    #   ★ 2026-12-10：slot 名从 night 改成 late —— 这一天里的 00:00 是它自己的
    #   尾巴，不是「前一夜」。不管它排在第几段，都得按发生先后来讲。
    first_night = (all_bs[0].get("slot") or "") in ("night", "late") if all_bs else False
    for i, b in enumerate(all_bs):
        who = b["agg"][0][0] if b["agg"] else ""
        seen[who] = seen.get(who, 0) + 1
        nth_of.append(seen[who])

        if i > 0:
            # ★ 空档要拿"上一段的结束"比，不是拿这一段自己的开始比。
            #   原来读的是 b.get("_prev")，而 _prev 从来没人设过 —— gap 恒为 0，
            #   于是「中间空了一大截」这句从没出现过。11-05 那篇从 00:00 跳到
            #   12:10、五个钟头没交代，就是这个 bug。
            # ★ 2026-12-10：两边都得是 day-clock 分钟。原来左边拿 to_min
            #   重算（00:02 → 2），右边是块的结束（1440 附近），一减就是
            #   −1400 那种数，空档话要么不说、要么算出几十个小时。
            prev_end = all_bs[i - 1]["end"]
            gap = b["start"] - prev_end
            if gap >= 120:
                when = lead_of(rnd, used, b["first"])
                key = "gap_long" if gap >= 400 else "gap_mid"
                sents.append(say_it(pick(rnd, used, key, pool(key)),
                                    lead=when, t=adur(gap * 60)))
                pos[i] = len(sents)
                no_time.add(i)          # 前一句的空档话已经报过钟点了
                # ★ 空档后面这一句也得守「按先后讲」的规矩：12-10 调试时
                #   这个分支漏传了 order_by_time，凌晨两段又被说反。
                sents.append(say(b, rnd, used, with_time=False,
                                 order_by_time=(b.get("slot") in ("night", "late"))))
                continue
        # 开头那句已经点明时段了，第一段就别再报一次钟点
        pos[i] = len(sents)
        sents.append(say(b, rnd, used,
                         with_time=(i > 0 or first_night),
                         order_by_time=(all_bs[i].get("slot") in ("night", "late"))))

    sents = [s for s in sents if s]
    # 相邻两段其实是同一件事（前面说「从头到尾玩单机游戏」，后面又说「玩单机游戏」）：
    # 换成「后来又…」，人写日记也会这么提一句，但不至于像复读机。
    # ★ 第三次起连「又」都不说了（again3）：同一篇里说三遍，比不说还假。
    for i in range(1, len(all_bs)):
        a0, a1 = all_bs[i - 1]["agg"], all_bs[i]["agg"]
        if not a0 or not a1 or a1[0][0] != a0[0][0] or i not in pos:
            continue
        if a1[0][1] / max(1, all_bs[i]["sec"]) < 0.6:
            continue                        # 这段还有别的事，别一句糊过去
        who = a1[0][0]
        when = "" if i in no_time else lead_of(rnd, used, all_bs[i]["first"])
        dur = adur(all_bs[i]["sec"])
        # ★ 一定要用 nth_of[i]（走到这一段时是第几次），不能用 seen.get(who)
        #   —— seen 是整篇跑完的总数，那样第三段和第四段都会读到 3，
        #   于是写出「剩下的时间也都在玩…。最后还是玩…。」两句连着（真犯过）。
        nth = nth_of[i] if i < len(nth_of) else 1
        if nth >= 4:
            # ★ 同一件事第四遍就干脆不说了。留着只会写出
            #   「又玩…。剩下的时间也都在玩…。最后还是玩…。」这种复读。
            sents[pos[i]] = ""
        elif nth == 3:
            sents[pos[i]] = say_it(pick(rnd, used, "again3", pool("again3", "{top}")),
                                   lead=when, top=who, dur=dur)
        else:
            sents[pos[i]] = say_it(pick(rnd, used, "again", pool("again")),
                                   lead=when, top=who, dur=dur)

    end_when = stime(last.get("end") or all_bs[-1]["first"])
    if total < 90 * 60:
        tail_key = "tail_short"
    elif hn < 6:
        tail_key = "tail_late"
    else:
        tail_key = "tail_normal"
    tail = say_it(pick_day(used, tail_key, pool(tail_key), seq + 3),
                  end=end_when, dur=adur(total), n=len(bs))

    # ★ 一句一句加句号，不要用逗号连成一长串 —— 试过，读起来像憋气。
    def para(ss):
        return "".join(s.rstrip("。") + "。" for s in ss if s)

    paras = []
    first = head + ("，" + sents[0] if sents else "")
    paras.append(para([first]))
    rest = sents[1:]
    if len(rest) >= 4:
        cut = len(rest) // 2
        paras.append(para(rest[:cut]))
        paras.append(para(rest[cut:] + [tail]))
    elif rest:
        paras.append(para(rest + [tail]))
    else:
        paras.append(para([tail]))

    text = "\n\n".join(p for p in paras if p)

    # ★ 压舱石：他自己写的那句「一句话总结」，原样放在最前面。
    #   模型/规则都写不出「玩单机游戏真好玩」这种话 —— 那是他的原话。
    #   位置选开头：日记的老写法就是先一句概括，再展开。
    mine = (day.get("summary") or "").strip()
    if mine:
        text = mine + "\n\n" + text

    return title(bs, total, rnd, used, seq), text


def short_top(s: str, n: int = 12) -> str:
    """标题里那个活动名，截到 n 个字，但**不许切在英文单词中间**。

    ★ 原来写的是 clean_app(top)[:8]，结果「用WorkBuddy」被切成「用WorkBud」
      —— 标题成了「用WorkBud的一天」。字数是死的，词是活的，退到词头。
    ★ 2026-12-10：截完还要把尾巴上的标点剁掉。12-08 那天的活动名是一句手记，
      正好第 12 个字停在「，」上，模板后面又补一个「，」——
      标题成了「上午上早八，吃晚饭睡觉，，剩下一点零碎」。
    """
    s = clean_app(s)
    if len(s) <= n:
        return s.strip(" ，,、；;：:。.…")
    s = s[:n]
    while s and s[-1].isascii() and s[-1].isalnum():
        s = s[:-1]
    s = s.strip(" ，,、；;：:。.…")
    return s or clean_app(s)[:n].strip(" ，,、；;：:。.…")


def title(bs: list, total: int, rnd, used=None, seq: int = 0) -> str:
    """标题：这一天的**主线**是什么。

    ★ 2026-12-10 改。原来挑的是「最大的那一块」，只要超过 100 分钟就套
      「全是 / 整天 / 没离开过」这种绝对话 —— 可那一块占全天多少，从来没看过。
      实测 20 篇里 14 篇在撒谎：12-05「全是吃饭的一天」实际只占 27%，
      11-28「games占去了这一天」只占 2%，11-22「几乎没换过」当天 13 行 38 段。
    ★ 现在按全天累计（不是按块）：那件事占 ≥70% 才许用绝对话（title_full），
      ≥45% 用缓和的说法（title_big），不到 45% 就老老实实说「几件事拼起来」。
    ★ 手记是整句话（「上午上早八，吃晚饭睡觉，下午上课」），塞进标题会读出残句，
      挑主线时直接跳过它。
    """
    used = used if used is not None else set()
    if total < 60 * 60:
        return say_it(pick_day(used, "title_zero", pool("title_zero"), seq))

    rows = [r for b in bs for r in (b.get("rows") or [])]
    top, top_sec = "", 0
    for name, sec in (agg_of(rows) if rows else []):
        if is_sentence(name) or "，" in name or "," in name:
            continue                # 整句话不当标题里的活动名
        top, top_sec = name, sec
        break
    if not top or not total:
        return say_it(pick_day(used, "title_zero", pool("title_zero"), seq), top="")

    top = short_top(top)
    share = top_sec / total
    if share >= 0.70:
        key = "title_full"
    elif share >= 0.45:
        key = "title_big"
    else:
        key = "title_small"
    # n 用中文数字：「记着4段的一天」是报表，「记着四段的一天」才是日记
    return say_it(pick_day(used, key, pool(key), seq + 5), top=top, n=_cn(len(bs)))
