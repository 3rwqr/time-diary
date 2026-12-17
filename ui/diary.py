"""每天一篇日记：把一天的时间记录交给模型，写成"人话"。

和「一句话总结」的区别，也是这个模块存在的理由：

    一句话总结   用户自己写的（或干脆空着）
    日记         机器写的，像日记本上那一段：有开头、有节奏、有具体做了什么

★ 为什么不能在前端做
  1. API Key 不能出现在浏览器里。哪怕只绑 127.0.0.1，页面上跑的脚本、
     装的扩展都读得到。key 只在服务端读、只用一次。
  2. 组装素材要用**已经按用户的改动算过**的那份表格（删掉的、改过时间的、
     拖起来合并的、他自己补的手记）。那套逻辑在 server.build_day 里，
     前端手上只有渲染用的 DOM。

★ 参考的是谁（2026-11-02 动手前搜的）
  · DayTrace（jmoraispk/daytrace，ActivityWatch 派生）：先把原始事件在本地
    压成"紧凑片段"再发，绝不把原始窗口标题、URL、进程路径整包丢给模型；
    发之前把要发什么、多长、大概多少钱说清楚。这里的清单只发**屏幕上看到的
    那几行**（程序名 + 内容 + 起止 + 时长），不发 exe 路径、不发 titles 全集。
  · 日记提示词的三条实测经验（多篇总结里一致）：要有"风格锚点"（写给未来的
    自己），要明确字数上限（不然模型能写 800 字），要一条不编造的兜底。

★ 存哪：data/diary/<日期>.json，和 notes / edits 放一起，备份时跟着 data 走。
  不是一个键塞进 notes —— 日记有标题、生成时间、是不是自动写的，这些都得留痕。
"""

import json
import os
import re
import socket
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlparse

# 一天一篇，正文不给它无限长。400 字是提示词里的要求，这里是硬闸：
# 模型抽风写了 3000 字，界面上那一块会把记录全推下去。
MAX_CHARS = 1200
MAX_TITLE = 24

DEFAULT_TIMEOUT = 75          # 一次生成最多等这么久（秒）。生成本身通常 8–20 秒

# ---------------------------------------------------------------- 存 / 读

def path(data_dir: str, date: str) -> str:
    return os.path.join(data_dir, "diary", f"{date}.json")


def load(data_dir: str, date: str):
    """读某天的日记。没有、坏了都返回 None（坏文件不该让整页打不开）。"""
    p = path(data_dir, date)
    try:
        with open(p, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    text = str(obj.get("text") or "").strip()
    if not text:
        return None
    return {
        "date": date,
        "title": str(obj.get("title") or "")[:MAX_TITLE],
        "text": text,
        "at": str(obj.get("at") or ""),
        "model": str(obj.get("model") or ""),
        # edited / edited_at：他在页面上手改过。改过之后这一篇就是"他的字"，
        # 凌晨那趟自动写不许再覆盖（见 server.py 的 diary_tick）。
        "edited": bool(obj.get("edited")),
        "edited_at": str(obj.get("edited_at") or ""),
        # engine：这一篇是谁写的。rule = 本机按规则拼的（没联网），llm = 调过模型。
        # 更早的文件里没这个字段 —— 那时候只有调模型一条路，按 model 认。
        "engine": str(obj.get("engine")
                      or ("rule" if obj.get("model") == "本机规则" else "llm")),
        "variant": int(obj.get("variant") or 0),
        "src": "auto" if obj.get("src") == "auto" else "manual",
        # partial = 写这篇的时候这一天还没过完（比如下午 3 点手动点的）。
        # 这种第二天凌晨会被自动重写一次，见 server 里的 diary_tick。
        "partial": bool(obj.get("partial")),
    }


def save(data_dir: str, date: str, rec: dict) -> dict:
    """落盘。原子替换，写到一半断电不会留下半个日记。"""
    p = path(data_dir, date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)
    return rec


def clean_text(s) -> str:
    """他在页面上手改的正文：**一个换行 = 一段**，空行丢掉，超长截断。

    ★ 和 front 的 cleanDiary() 同一套规则（ui/static/app.js）。两边都做不是重复：
      前端做是为了当场看得到结果，后端做是因为请求可以绕过前端。
    ★ 连着两个空行也压成一段 —— 界面上段落是拿 \\n 切的，存进去的空行
      下次读出来还是会被切掉，留着只是让文件里多几行没用的。
    """
    raw = str(s or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for ln in raw.split("\n"):
        one = re.sub(r"[ \t\u3000]{2,}", " ", ln).strip()
        if one:
            lines.append(one)
    return "\n".join(lines)[:MAX_CHARS].strip()


# 英文单词 = 连着两个以上的英文字母。单个字母（a、X）不算，数字不算。
_EN_WORD = re.compile(r"[A-Za-z]{2,}")


def english_words(rec) -> list:
    """日记（标题 + 正文）里出现的英文单词：去重，按第一次出现的顺序返回。

    为什么要有这个（2026-12-17）：晚上那条「有英文要改一下」的提醒要看它 ——
    程序名改了中文，可日记里还留着「Phantom Blade」这种英文，过几天照样看不懂。
    只认**连着两个以上字母**的词：单个字母、纯数字、标点都不是"英文内容"。
    大小写不同算同一个词（Steam / steam 只报一次，按第一次见到的样子写）。
    """
    if not rec:
        return []
    text = f"{rec.get('title') or ''}\n{rec.get('text') or ''}"
    out, seen = [], set()
    for w in _EN_WORD.findall(text):
        k = w.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(w)
    return out


# ---------------------------------------------------------------- 网络

def net_check(base_url: str, timeout: float = 3.0) -> dict:
    """有没有网 —— 只回答这一件事，用"能不能连上模型那台机器"来判。

    ★ 不用 http 请求探：真正要问的是"从这里能不能到那台主机"。
      连上 443 就说明 DNS 通了、路由通了、对方在听；至于 key 对不对、
      模型名对不对，那是下一步的事，不该混进"有没有网"里报错。
    ★ 也不 ping 百度：能用模型 = 能到模型那台机器。连百度通、模型接口被墙，
      照样写不成，这时候告诉用户"有网"是在骗他。
    """
    try:
        u = urlparse(base_url if "//" in base_url else "https://" + base_url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme != "http" else 80)
    except ValueError:
        return {"ok": False, "host": "", "ms": 0, "error": "接口地址写得不对"}
    if not host:
        return {"ok": False, "host": "", "ms": 0, "error": "接口地址里没有主机名"}
    t0 = datetime.now()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError as e:
        return {"ok": False, "host": host, "ms": 0,
                "error": f"连不上 {host}（{e.__class__.__name__}）"}
    ms = int((datetime.now() - t0).total_seconds() * 1000)
    return {"ok": True, "host": host, "ms": ms, "error": ""}


# ---------------------------------------------------------------- 素材 → 提示词

def _dur(sec) -> str:
    sec = max(0, int(round(float(sec or 0))))
    m = round(sec / 60)
    if m < 1:
        return f"{sec} 秒"
    if m < 60:
        return f"{m} 分"
    h, rm = divmod(m, 60)
    return f"{h} 小时 {rm} 分" if rm else f"{h} 小时"


def row_sentence(r: dict) -> str:
    """一条记录在纸面上是哪句话。

    ★ 和前端 autoText() 一个规则：改过的那句（note）来了就用它，一个字都不掺；
      没改过才拼「程序名 + 连接词 + 内容」。两处不一致会出现"表格上写 A、
      日记里说的是 B"这种对不上的事（这个项目已经为「两套规则」栽过两次）。
    """
    note = (r.get("note") or "").strip()
    if note:
        return note
    app = (r.get("app") or "").strip()
    detail = (r.get("detail") or "").strip()
    joiner = r.get("joiner")
    if joiner is None:
        joiner = " "
    return (app + (joiner if app and detail else "") + detail).strip() or "（没写内容）"


def day_lines(day: dict) -> list:
    """表格 → 一行行给模型看的素材。不带 exe、不带原始标题。"""
    out = []
    for r in day.get("rows") or []:
        start = (r.get("start") or "").strip()
        end = (r.get("end") or "").strip()
        when = f"{start}–{end}" if end else f"{start} 起（还在进行）"
        sent = row_sentence(r)[:80]
        out.append(f"{when}（{_dur(r.get('sec'))}）{sent}")
    return out


SYSTEM = """你在替一个人写日记。他电脑里有一份时间记录，记着这一天每个时间段在哪个程序、在做什么。
你要把它写成他自己那天晚上写的一篇日记。

写法：
· 第一人称「我」，中文，像写给以后的自己看
· 200 到 400 字，两三段，段与段之间空一行；不要分点、不要小标题、不要表格、不要逐条罗列时间
· 提炼，不要流水账：把零碎的小段合成「上午在弄什么」「下午出去了一趟」这样的几件事，写出一整天的节奏
· 具体：写明做过的事（改了哪个文件、看了什么、玩了什么），不要用「处理事务」「休闲娱乐」这种笼统的词
· 只写记录里看得出来的。心情、天气、和谁说了话、吃了什么 —— 看不出来就不写，绝不编
· 不评价效率高低，不给建议，不喊口号，不总结陈词
· 不出现「记录」「数据」「时间管理」「自动生成」这类词，也不要提到有人在帮你写
· 平淡的一天就写成平淡的一天；记录很少就老实写一小段，不要凑字数

输出格式（严格照做，不要任何多余的话）：
第一行：标题：十二个字以内的标题
第二行：空行
第三行开始：正文"""


def build_messages(day: dict) -> list:
    """整个提示词。测试直接看这里 —— 素材错了，模型写得再顺也是错的。"""
    date = day.get("date") or ""
    try:
        d = datetime.strptime(date, "%Y-%m-%d")
        weekday = "周" + "一二三四五六日"[d.weekday()]
        head = f"日期：{d.year}年{d.month}月{d.day}日，{weekday}"
    except ValueError:
        head = f"日期：{date}"

    parts = [head, f"这一天有记录的时间一共 {_dur(day.get('total'))}。", ""]
    lines = day_lines(day)
    parts.extend(lines if lines else ["（这一天没有留下任何记录）"])

    allday = [a.get("app") or a.get("detail") or "" for a in (day.get("allday") or [])]
    allday = [a for a in allday if a]
    if allday:
        parts.append("")
        parts.append("一直开着的程序：" + "、".join(dict.fromkeys(allday)))

    note = (day.get("summary") or "").strip()
    if note:
        parts.append("")
        parts.append(f"我自己写的一句总结：{note}")

    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join(parts)},
    ]


# ---------------------------------------------------------------- 回信 → 标题 + 正文

def parse_reply(text: str) -> tuple:
    """模型回了什么 → (标题, 正文)。认不出来就当整段是正文，标题空着。

    ★ 为什么不要求它回 JSON：中文模型在 JSON 里容易把换行写成 \\n、
      或者干脆多一句"好的，以下是日记"。一个冒号比一堆引号好拆。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return "", ""
    lines = raw.split("\n")
    title = ""
    body_start = 0

    # 找第一行非空的，看它是不是标题行（前面可能有一行 ``` 或者空行）
    is_title = False
    for i, ln in enumerate(lines):
        s = ln.strip().strip("*_` ")
        if not s:
            body_start = i + 1
            continue
        for pre in ("标题：", "标题:", "题目：", "题目:", "Title:", "title:"):
            if s.startswith(pre):
                title = s[len(pre):].strip().strip("《》\"'“”*_ ")
                is_title = True
                break
        if not is_title and s.startswith("#"):
            head = s.lstrip("#").strip()
            if head:
                title, is_title = head, True
        # ★ 只要那一行**是**标题行，就整行跳过 —— 哪怕冒号后面是空的。
        #   不然模型回了「标题：」却没写标题时，这半句会留在正文第一行里。
        body_start = i + 1 if is_title else i
        break

    body = "\n".join(lines[body_start:])
    body = body.replace("```", "")
    # 三段以上的空行压成两行：模型爱在段落之间留白太多
    while "\n\n\n" in body:
        body = body.replace("\n\n\n", "\n\n")
    body = body.strip()
    title = title[:MAX_TITLE]
    return title, body[:MAX_CHARS]


# ---------------------------------------------------------------- 调模型

def call_llm(base_url: str, api_key: str, model: str, messages: list,
             timeout: float = DEFAULT_TIMEOUT) -> dict:
    """打一次 OpenAI 格式的 /chat/completions。失败抛 RuntimeError（人话）。

    ★ 用 urllib 不用 requests：这个项目的一个约定是"Python 装好就能跑"，
      不引入第三方库（见 tray.py 开头）。换机器、以后打包 exe 都省事。
    """
    if not api_key:
        raise RuntimeError("还没填 API Key（设置 → 日记）")
    if not model:
        raise RuntimeError("还没填模型名（设置 → 日记）")

    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise RuntimeError("还没填接口地址（设置 → 日记）")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.8,
        "max_tokens": 900,
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:400]
        except OSError:
            pass
        # 从 {"error":{"message":"..."}} 里挑出那句人话；挑不出就丢原文一小段
        msg = ""
        try:
            obj = json.loads(detail)
            err = obj.get("error")
            msg = (err.get("message") if isinstance(err, dict) else str(err)) or ""
        except (ValueError, AttributeError):
            msg = detail.strip()
        if e.code in (401, 403):
            raise RuntimeError(f"Key 不对或没有权限（{e.code}）。去设置里重填一次")
        if e.code == 404:
            raise RuntimeError(f"接口地址或模型名不对（404）。检查「接口地址」「模型名」")
        if e.code == 429:
            raise RuntimeError("请求太频繁或余额不足（429），过一会儿再试")
        raise RuntimeError(f"接口返回 {e.code}：{(msg or '没有说明')[:160]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上接口：{e.reason}")
    except socket.timeout:
        raise RuntimeError(f"等太久没回（超过 {int(timeout)} 秒）")
    except OSError as e:
        raise RuntimeError(f"网络出错：{e}")

    try:
        obj = json.loads(body)
        choice = (obj.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content") or "").strip()
    except (ValueError, AttributeError, IndexError):
        raise RuntimeError(f"接口回的不是预期格式：{body[:160]}")
    if not content:
        # 思考型模型有时只回 reasoning_content，content 是空的
        raise RuntimeError("模型没给正文（可能只回了思考过程）。换一个模型名试试")
    usage = obj.get("usage") or {}
    return {"content": content,
            "tokens": int(usage.get("total_tokens") or 0),
            "model": model}
