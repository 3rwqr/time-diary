"""表格上那些还是英文的程序名：挑出来问他一次，问完就别再问。

用户原话（2026-12-12，用户第六十八轮）：
    「一天中有英文进程会直接把英文列上去，导致过几天看不懂当时在干啥，
      我建议出现新的英文后在每天的总结后也出现一个类似每天补时间的弹窗，
      能把当天的用英文记录改成中文，改一次后以后都不需要再问了，
      如果当时选择不改以后也不用再问」

这一层只管三件事：
    ① **哪些名字还得问** —— 这一天里显示出来的程序名，一个汉字都没有、
       他又没决定过（没改过名、也没说过"不改"），就该端上来问一句。
    ② **他答了之后怎么记** —— 改名写 `names/overrides.json`（采集和读数据
       两边都查这张表，所以改完**这一天和以前的记录一起变**）；
       "以后不问" 写 `names/skip.json`。
    ③ **这一天问过没有** —— 存在 `data/nameask/<日期>.json`。

★ 为什么"改一次以后都不用问"是自动成立的：`overrides.json` 是按 exe 名查的
  （见 naming/resolver.py 的 normalize_exe），一个程序只有一个名字。
  改完这一条，明天新记的、上个月旧记的，显示出来都是新名字，
  于是"还是英文"这个判据再也不会命中它 —— 不需要额外记一份"问过了"。

★ 为什么"不改"要单独记：他不改，说明这个名字他就认（Snipaste、WizTree），
  可它照样是英文。不单独记的话，每天都会被同一批名字问一遍。

★ 为什么不用 AI 翻译：和 naming/resolver.py 同一个理由 —— 同一个程序几年后
  还得叫同一个名字，而模型每次给的都可能不一样。这里只提供"该问了"和"存下来"，
  名字由他自己写。

参考过的现成做法（思路，不是代码）
--------------------------------
· RescueTime 的 Activities 页：认不出来的活动单独收进一个 Uncategorized 池，
  有个「Sort uncategorized」按钮只列这些，让你一次处理完；
  每条还有「Ignore this activity forever」，点了以后彻底不再出现。
  我们这两个按钮就是它的「改名」和「Ignore forever」。
· ActivityWatch 的 `title_cleaning_rules`：按程序配"正则 → 替换"。
  它解决的是标题尾巴，不是程序名；但它确认了一件事 ——
  这种表要**按程序**存，不能按记录存，否则每天都要重配一遍。
"""

import json
import os
import re

CJK = re.compile(r"[\u4e00-\u9fff]")
# 规范化后的 exe 键（naming/resolver.normalize_exe 的输出）：小写字母数字。
KEY_OK = re.compile(r"^[a-z0-9]{1,64}$")

NAME_MAX = 24
SKIP_FILE = "skip.json"
OVERRIDE_FILE = "overrides.json"
STATE_DIR = "nameask"          # data/nameask/<日期>.json


# ---------------- 什么算「还是英文」 ----------------

def is_english(name: str) -> bool:
    """这个名字该不该问他。

    判据只有两条：**一个汉字都没有**，但**有英文字母**。

    ★ 为什么不用"是不是 ASCII"：`12345`、`---`、`（未知）` 这类既没有汉字也没有
      字母，问他"改成什么"是没有意义的 —— 那不是名字，是垃圾。
    ★ 为什么不排除 QQ / WPS / Steam 这种通用缩写：它们确实没汉字。
      但他要是觉得不用改，点一次「以后不问」就永久解决了 ——
      让判据保持一条、可解释，比在代码里堆一张"这些不算英文"的名单强。
    """
    s = name or ""
    if CJK.search(s):
        return False
    return bool(re.search(r"[A-Za-z]", s))


def key_ok(key: str) -> bool:
    return bool(KEY_OK.match(key or ""))


def clean_name(name: str) -> str:
    """他填的新名字：去空白、限长。不合格返回空字符串。

    ★ 换行 / 制表符一律压成空格：粘贴进来的一句话不该把表格撑成两行。
    """
    s = re.sub(r"\s+", " ", str(name or "")).strip()
    if not s or len(s) > NAME_MAX:
        return ""
    # ★ 必须带汉字：不改字的"改名"没有意义 —— 英文换成英文，明天照样看不懂。
    #   真要保留英文原样（Steam、QQ），那颗按钮叫「以后不问」。
    if not CJK.search(s):
        return ""
    return s


# ---------------- 两张表 ----------------

def _load(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return default
    return obj if isinstance(obj, type(default)) else default


def _save(path: str, obj) -> None:
    """先写 .tmp 再替换：写到一半断电不会留下半个表。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def skip_path(names_dir: str) -> str:
    return os.path.join(names_dir, SKIP_FILE)


def overrides_path(names_dir: str) -> str:
    return os.path.join(names_dir, OVERRIDE_FILE)


def load_skip(names_dir: str) -> dict:
    """{exe 键: 说"不改"的那天}。文件没有 / 坏了 = 一个都没拒绝过。"""
    obj = _load(skip_path(names_dir), {})
    keys = obj.get("keys") if isinstance(obj.get("keys"), dict) else {}
    return {str(k): str(v) for k, v in keys.items() if key_ok(str(k))}


def load_overrides(names_dir: str) -> dict:
    """{exe 键: 他定的名字}。和 ui/server.py 的 _overrides() 读的是同一份文件。"""
    return {str(k): str(v) for k, v in _load(overrides_path(names_dir), {}).items()}


def save_alias(names_dir: str, key: str, name: str) -> str:
    """把这个程序的名字定下来。返回存进去的名字；不合格抛 ValueError。"""
    if not key_ok(key):
        raise ValueError("不知道该改哪个程序")
    got = clean_name(name)
    if not got:
        raise ValueError("名字里要有汉字，写短一点（最多 %d 字）" % NAME_MAX)

    p = overrides_path(names_dir)
    table = load_overrides(names_dir)
    table[key] = got
    _save(p, table)

    # 他先说过"不改"、后来又改主意了：那条拒绝要撤掉，
    # 否则 skip 里还留着这个键，下一个人（或下一次重装）看到的是"已拒绝"。
    if key in load_skip(names_dir):
        unignore(names_dir, key)
    return got


SKIP_NOTE = ("点过「以后不问」的程序。键是规范化后的 exe 名"
             "（见 naming/resolver.py 的 normalize_exe）。删掉一行，下次会重新问。")


def _write_skip(names_dir: str, table: dict) -> dict:
    """整张 skip 表落盘。空表就把文件删掉 —— 留一个 `{"keys": {}}` 在那儿，
    他自己打开看会以为坏了。"""
    if not table:
        try:
            os.remove(skip_path(names_dir))
        except OSError:
            pass
        return {}
    _save(skip_path(names_dir), {"_说明": SKIP_NOTE,
                                 "keys": dict(sorted(table.items()))})
    return table


def ignore(names_dir: str, key: str, date: str = "") -> dict:
    """他说"以后不问"。返回整张表。"""
    if not key_ok(key):
        raise ValueError("不知道该跳过哪个程序")
    table = load_skip(names_dir)
    table[key] = date or ""
    return _write_skip(names_dir, table)


def unignore(names_dir: str, key: str) -> dict:
    table = load_skip(names_dir)
    table.pop(key, None)
    return _write_skip(names_dir, table)


# ---------------- 哪几个还得问 ----------------

def pending(items, decided) -> list:
    """把一天的记录聚成"还得问的那几个程序"。

    items  —— 每条记录的 {key, name, sec, title}：
              key 是 exe 键，name 是**现在显示的名字**（已经过 overrides/词典
              翻译，见 ui/server.py 的 renamed），sec 是秒数，title 是原始标题。
    decided —— 已经决定过的键（改过名的 + 说过不改的），一个集合。

    返回按用时从长到短排好的一张表；用时一样长的按名字排，保证两次结果一样。

    ★ 为什么要按 exe 聚合、不按名字聚合：同一个程序可能今天叫这个、明天叫那个
      （目录名变了、词典补了），但"要不要问"这件事只看 exe ——
      他改的是那个程序，不是那串字母。
    """
    decided = set(decided or ())
    agg = {}
    for it in items or []:
        key = str(it.get("key") or "")
        if not key_ok(key) or key in decided:
            continue
        name = str(it.get("name") or "").strip()
        if not is_english(name):
            continue
        try:
            sec = float(it.get("sec") or 0)
        except (TypeError, ValueError):
            sec = 0.0
        cur = agg.get(key)
        if cur is None:
            cur = {"key": key, "name": name, "sec": 0.0, "n": 0,
                   "exe": str(it.get("exe") or ""), "sample": "",
                   # 卡片上照原样画那一段（几点到几点）—— 取最长的那一条：
                   # 那一条最像"他记得的那次"，拿它问他最容易想起来。
                   "start": "", "end": "", "next": False, "_one": -1.0}
            agg[key] = cur
        cur["sec"] += max(0.0, sec)
        cur["n"] += 1
        if sec > cur["_one"]:
            cur["_one"] = sec
            cur["start"] = str(it.get("start") or "")
            cur["end"] = str(it.get("end") or "")
            cur["next"] = bool(it.get("next"))
        if not cur["exe"] and it.get("exe"):
            cur["exe"] = str(it["exe"])
        # 例句：挑第一个"和名字不一样"的标题 —— 名字本身写一遍是废话
        t = str(it.get("title") or "").strip()
        if t and not cur["sample"] and t.lower() != name.lower():
            cur["sample"] = t[:60]

    out = sorted(agg.values(), key=lambda d: (-d["sec"], d["name"]))
    for d in out:
        d["sec"] = int(d["sec"])
        d.pop("_one", None)
    return out


# ---------------- 这一天问过没有 ----------------

def state_path(data_dir: str, date: str) -> str:
    return os.path.join(data_dir, STATE_DIR, f"{date}.json")


def load_state(data_dir: str, date: str) -> dict:
    """{asked, saved, ignored}。没有 / 坏了 = 还没问过。"""
    obj = _load(state_path(data_dir, date), {})
    out = {"asked": bool(obj.get("asked"))}
    for k in ("saved", "ignored"):
        try:
            out[k] = max(0, int(obj.get(k) or 0))
        except (TypeError, ValueError):
            out[k] = 0
    return out


def patch_state(data_dir: str, date: str, **kw) -> dict:
    st = load_state(data_dir, date)
    for k, v in kw.items():
        if k in ("saved", "ignored"):
            st[k] = int(st.get(k) or 0) + int(v or 0)
        elif k == "asked":
            st[k] = bool(v)
    p = state_path(data_dir, date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)
    return st
