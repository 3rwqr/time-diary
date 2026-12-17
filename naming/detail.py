"""从窗口标题里认出「具体在干什么」。

为什么要有这一步
----------------
每条记录本来就存了两个东西：`app`（程序名）和 `title`（窗口标题）。
app 是「看视频」，title 是「Vibe知识大赏 | 大模型推理引擎vLLM 是什么？」。
表格一直只显示前者 —— 等于把最有用的那半句话扔了。

这个模块负责把 `title` 洗成一句能放进表格的话：
    看视频   +   Vibe知识大赏 | 大模型推理引擎vLLM 是什么？   →   「大模型推理引擎vLLM 是什么？」
    刷短视频  +   短视频                                        →   （空，标题就是程序名，没有新信息）
    听歌    +   某首歌 - 某歌手                             →   「某首歌 - 某歌手」

认不出来就返回空字符串，表格只显示程序名 —— **宁可少写，不能写错**。

参照了三个现成做法（都不是照抄代码，是照搬思路）
------------------------------------------------
· ProcrastiTracker —— 同时记进程名和窗口标题，靠解析标题把统计做到「内容」级；
  标题没有信息的应用，退回进程级统计。我们这里就是那个「退回」。
· ActivityWatch 的 aw-watcher-window —— 它有个 `title_cleaning_rules`，按程序
  配正则把「 - Mozilla Firefox」这类尾巴剥掉。我们省掉了配置文件，内置一张表：
  个人用的软件，常见的就那几个，不值得为它加一页设置。
· PinTime —— 它把「窗口标题」和「从标题里识别出的文档名」当成两个字段存。
  这个区分很重要：标题是原始素材，这里返回的才是给人看的。

为什么不用 AI
-------------
这是「剥壳 + 判空」，结果是确定的。同一句话今天明天必须洗成同一个样子，
隔几个月翻日记才不会一会儿「看《vLLM 是什么》」一会儿「vLLM 科普视频」。
"""

import os
import re

# 零宽字符：Edge 的窗口标题里混着 \u200b（「Microsoft​ Edge」看着正常，
# 正则却匹配不上）。先统一清掉，后面所有规则才靠得住。
ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060\ufeff]")

# 标签页数量尾巴：Edge/Chrome 多标签时写「页面标题 和另外 2 个页面」。
MANY_PAGES = re.compile(r"\s+(?:和另外|and\s+\d+\s+more)\s*\d*\s*个?页面?", re.I)

# 未读计数前缀：「(3) 微信」
UNREAD = re.compile(r"^\s*[(（]\d{1,3}[)）]\s*")

# 标题尾巴上「应用在自称」的那些名字。app 名多半是简称（看视频 / 用Edge上网），
# 和标题里写的全名对不上，所以这张表单独列，不能靠和 app 比。
SELF_NAME = (
    r"Microsoft\s*Edge|Google\s*Chrome|Mozilla\s*Firefox|Firefox|Chromium|Brave|"
    r"Visual\s*Studio\s*Code|\bVS\s*Code\b|PyCharm|IntelliJ\s*IDEA|"
    r"Microsoft\s*Word|Microsoft\s*Excel|Microsoft\s*PowerPoint|"
    r"Word|Excel|PowerPoint|WPS\s*Office|WPS|Adobe\s*Acrobat(?:\s*Reader)?(?:\s*DC)?|"
    r"Notepad\+\+|Notepad|记事本|"
    r"网易云音乐|QQ音乐|Spotify|PotPlayer|VLC(?:\s*media\s*player)?|"
    r"视频站|videoa|短视频|豆包|微信|WeChat"
)
TAIL_SEP = re.compile(r"\s+[-–—|·]\s+(" + SELF_NAME + r")\s*$", re.I)

# Edge 的「配置文件」名会夹在标题和浏览器名中间（「预览 和另外 2 个页面 - 个人 - Microsoft Edge」）。
# 剥掉浏览器名之后，剩一个孤零零的「- 个人」，看着像正文，其实是配置文件名。
PROFILE_TAIL = re.compile(
    r"\s+[-–—|]\s*(个人|工作|默认|default|work|personal|profile\s*\d+)\s*$", re.I)

# 通用「标题 - 副标题」结尾，用来判断副标题是不是就等于应用名
LAST_SEG = re.compile(r"^(.*\S)\s+[-–—|]\s+([^-–—|]{1,24})$")

# 像文件名的东西。命中的话一定是真内容（「需求.docx」「api.py」），
# 哪怕只有三五个字符也不能当噪音扔掉。
FILE_NAME = re.compile(
    r"[^\s/\\:*?\"<>|]+\.(?:py|js|ts|tsx|jsx|json|md|txt|log|csv|html|css|yml|yaml|toml|ini|"
    r"docx?|xlsx?|pptx?|pdf|psd|ai|sketch|fig|png|jpe?g|gif|bmp|webp|svg|"
    r"mp4|mkv|avi|mov|webm|mp3|flac|wav|m4a|zip|rar|7z|exe|bat|ps1)\b", re.I)

# 剥完壳之后，这些词等于「没有信息」。
# 一张表而不是一堆 if：以后遇到新的「门面标题」，往里加一行就行。
NOISE_WORDS = (
    "videoa", "视频站", "videoapp", "短视频", "youtube", "videob",
    "microsoft", "google", "chrome", "edge", "firefox", "chromium",
    "workbuddy", "豆包", "wechat", "微信", "qq", "tim",
    "untitled", "no title", "无标题", "未命名",
    "新建标签页", "新标签页", "newtab", "主页", "首页", "开始页", "起始页",
    "programmanager", "programmanager",
)

# 「玩单机游戏」这类：游戏窗口的标题就是游戏名，加了也只是把同一件事写两遍。
GAME_PREFIX = "玩"

# ——— 2026-11-01 用户：「红色矩形中的文字没必要写」 ———
# 窗口标题偶尔抓到的是「半成品」，不是「在干什么」：
#   127.0.0.1_/    Edge 页面还没加载完，地址栏顶替了标题
#   undefined      B 站客户端切页那一帧，前端变量漏成了标题
#   about:blank    空白页
# 这种东西放进日记，等于在句子中间塞一个占位符。宁可这一行只写程序名。
JUNK_TITLES = {
    "undefined", "null", "nan", "none", "true", "false", "infinity",
    "[object object]", "object object", "about:blank", "about:newtab",
    "chrome://newtab", "edge://newtab", "无标题", "untitled",
    # 对话框标题：这些是「点了哪个按钮」，不是「在干什么」
    "另存为", "打印", "保存", "打开", "下载", "save as", "print",
}

# 整句就是一个地址：主机[:端口] 加路径，一个实词都没有。
#   「127.0.0.1_/」「localhost:8080/」「192.168.1.1/admin」
# 注意判据是「**整句**长得像地址」，不是「含有地址」——
# 「在 127.0.0.1 上调接口」这种有上下文的话要留下。
ADDR_ONLY = re.compile(
    r"^(?:https?://|file:///)?"
    r"(?:localhost|(?:\d{1,3}\.){3}\d{1,3}|(?:[\w-]+\.)+[a-z]{2,})"
    r"(?::\d{2,5})?"
    r"(?:[_/\\].*)?$",
    re.I,
)

# 「栏目 | 标题」把栏目名摘掉：
#   「Vibe知识大赏 | 大模型推理引擎vLLM 是什么？」→ 后半句才是内容
# 取**较长**的那一段而不是固定取后面 —— 也有「标题 | 站名」的写法，
# 哪个长哪个就多半是正文。
BAR_SPLIT = re.compile(r"\s*[|｜]\s*")

# 一行"药丸"里的字数上限。60 字能占满整行还折行，
# 而标题里真正的信息前 40 来个字就说完了（后面多是「- 站名」「| 频道」）。
MAX_LEN = 48


def _clip(t: str) -> str:
    """超长就截断并补省略号 —— 硬切一刀看着像数据被吃了。"""
    return t if len(t) <= MAX_LEN else t[:MAX_LEN] + "…"


def _norm(s: str) -> str:
    """只留中文、字母、数字，全小写。用来判断「两句话是不是同一件事」。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def _clean(title: str) -> str:
    """剥壳：去掉窗口标题里所有不属于内容的部分。"""
    t = ZERO_WIDTH.sub("", title or "").strip()
    if not t:
        return ""
    t = UNREAD.sub("", t)
    t = MANY_PAGES.sub("", t)

    # 尾部「 - 应用名」可能连着两层（「页面 - 个人 - Microsoft Edge」），剥到剥不动为止
    for _ in range(3):
        before = t
        t = TAIL_SEP.sub("", t)
        if t == before:
            break
    t = PROFILE_TAIL.sub("", t)

    # 路径开头的（「C:\Users\...\笔记.md - 记事本」）：只留文件名，路径没人想看
    if re.search(r"[A-Za-z]:\\", t):
        m = FILE_NAME.search(t)
        if m:
            t = m.group(0)

    # 「栏目 | 标题」：栏目名对"在干什么"没有帮助，留长的那一段。
    # 先扔掉像「Wallpapers.com」那种纯站名的段再挑 —— 否则站名比标题长，
    # 「图片 |免费高分辨率博客与社交图片 |Wallpapers.com」会挑出站名然后整条作废。
    if BAR_SPLIT.search(t):
        seg = [s.strip() for s in BAR_SPLIT.split(t) if s.strip()]
        if len(seg) >= 2:
            keep = [s for s in seg if not _junk(s)] or seg
            t = max(keep, key=len)

    t = re.sub(r"\s{2,}", " ", t).strip(" -–—|·:：")
    return t


def _junk(t: str) -> bool:
    """剥完壳之后是不是一个「不是内容的字符串」。"""
    low = t.lower().strip(" ._-/:")
    if not low or low in JUNK_TITLES:
        return True
    # 整句就是地址（127.0.0.1_/ / localhost:8080）—— 这只是"在哪个页面"
    return bool(ADDR_ONLY.match(t.strip()))


def _same_thing(a: str, b: str) -> bool:
    """a 和 b 说的是不是同一个东西（一个包含另一个，且差别很小）。"""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    return short in long_ and len(long_) - len(short) <= 2


def _left_words(t: str) -> int:
    """把「等于没说的词」全删掉之后，还剩多少个实字。"""
    rest = _norm(t)
    for w in NOISE_WORDS:
        rest = rest.replace(_norm(w), "")
    return len(rest)


def _mentions_site(t: str) -> bool:
    """标题里有没有「某某网站」的名字。

    ★ 这条是判「门面话」的关键，不能只看字数。
      「视频站 (゜-゜)つロ 干杯~-videoa」剥完只剩「干杯」两个字，
      「预览」也只有两个字 —— 字数一模一样，一个是首页口号，一个是真标题。
      区别只有一个：前者提到了网站，后者没提。
      所以判据是「字很少 **并且** 在说网站名」，不是「字很少」。
    """
    n = _norm(t)
    return any(_norm(w) and _norm(w) in n for w in NOISE_WORDS)


def detail(app: str, title: str) -> str:
    """返回「具体在干什么」的一句话；认不出来返回空字符串。

    app 是程序名（看视频 / 刷短视频），title 是原始窗口标题。
    """
    if not title:
        return ""
    # 游戏没得再具体：app 已经写成「玩单机游戏」了
    if (app or "").startswith(GAME_PREFIX):
        return ""

    t = _clean(title)
    if not t:
        return ""

    # ⓪ 抓到了半成品（undefined / 127.0.0.1_/）—— 这不是内容，是占位符
    if _junk(t):
        return ""

    # ① 标题就是程序名本身（短视频 / WorkBuddy / videob）—— 没有新信息
    if _same_thing(t, app):
        return ""

    # ② 剥完只剩「某某网站」的门面话（视频站干杯、新建标签页）—— 也没有新信息
    if not FILE_NAME.search(t):
        left = _left_words(t)
        if left == 0:
            return ""              # 整句都是噪音词
        if left < 4 and _mentions_site(t):
            return ""              # 字少、又在说网站名 = 门面

    # ③ 只由符号和数字组成（「● ● ●」「- - -」）
    if not re.search(r"[0-9a-zA-Z\u4e00-\u9fff]", t):
        return ""

    return _clip(t)


def explain(app: str, title: str) -> str:
    """和 detail 一样，但把「为什么丢掉」也说出来。调规则的时候用。"""
    if not title:
        return "（没有标题）"
    if (app or "").startswith(GAME_PREFIX):
        return "（游戏，不显示）"
    t = _clean(title)
    if not t:
        return "（剥完是空的）"
    if _junk(t):
        return f"（半成品标题「{t[:20]}」，不是内容）"
    if _same_thing(t, app):
        return f"（等于程序名「{app}」）"
    if not FILE_NAME.search(t):
        left = _left_words(t)
        if left == 0:
            return "（整句都是噪音词）"
        if left < 4 and _mentions_site(t):
            return f"（剩 {left} 个实字 + 提到网站名，判为门面话）"
    return _clip(t)


if __name__ == "__main__":
    import json
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)

    # 拿 data/ 里的真实记录过一遍：看得见的才是真问题
    seen = set()
    print(f"{'程序':<14}{'原始标题':<46}→  结果")
    print("-" * 108)
    for name in sorted(os.listdir(os.path.join(root, "data"))):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(root, "data", name), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                key = (r.get("app", ""), r.get("title", ""))
                if key in seen:
                    continue
                seen.add(key)
                got = detail(*key)
                src = got or explain(*key)
                print(f"{key[0]:<14}{key[1][:42]:<46}→  {src}")
