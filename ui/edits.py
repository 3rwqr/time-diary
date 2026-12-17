"""用户手动改过的记录：删掉某一条、把它的开始/结束时间改掉，或者凭空补一条。

和 notes.py 是同一个道理，也是同一个位置：**账本一个字节都不碰**。

`data/*.jsonl` 是采集器写的账本 —— 对账、封口、丢重复都会把整个文件重写一遍。
用户删掉的记录如果真从账本里抹掉，下次对账就再也找不回来了；
用户改过的时间如果写回账本，"机器看到的"和"人记得的"就混成一件事了。

所以另开一张表：`data/edits/<日期>.json`

    {"740e5cc2044d": {"del": 1}}                 ← 删掉这一条
    {"5f473b3e4023": {"s": "00:03", "e": "00:12"}}  ← 时间改成 00:03 – 00:12
    {"m0x7f3k2a":   {"add": 1, "s": "12:00", "e": "13:00",
                     "text": "下楼吃饭"}}          ← 账本里根本没有这一条

键和 notes.py 用的是**同一个身份**：那一行第一条原始记录的 sid（md5(exe|start)）。
既然同一个键，那就把两件事存在两个文件里 —— 一条记录被删掉时，
它那句手写的说明还在；用户点「撤销」，说明也跟着回来。

`add` 那种是例外：账本里没有它，所以它没有 sid，键是前端发过来的
（`m` + 一串时间戳/随机数，见 app.js 的 newKey）。它删掉就整条消失，
撤销靠前端把内容重新发一遍 —— 没有"藏起来"这个中间状态。

ActivityWatch 也是这个路子：事件照存，另有一层"用户动过什么"的记录。
"""

import json
import os
from datetime import datetime, timedelta

# 一天里最晚的一刻。终点允许到 24:00 —— 23:50 到 24:00 是十成十的十分钟，
# 但 00:00 不行：那样算出来是 0 分钟，而且和"第二天的 00:00"分不开。
MINUTE_MAX = 24 * 60


def path(data_dir: str, date: str) -> str:
    return os.path.join(data_dir, "edits", f"{date}.json")


def load(data_dir: str, date: str) -> dict:
    """读某天的改动表。文件不在、坏了，都当"没改过"。"""
    p = path(data_dir, date)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if k and isinstance(v, dict):
            out[str(k)] = v
    return out


# ---------------- 时间串 ----------------

def norm_hhmm(text) -> str:
    """把用户可能打的各种写法收成 `HH:MM`；认不出来返回空字符串。

    认这些（都是真人会随手打的）：
        9:5   → 09:05      0905 → 09:05      9：5（全角冒号）→ 09:05
        9.05  → 09:05      9    → 09:00      24:00 → 24:00（终点专用）
    """
    s = str(text or "").strip().replace("：", ":").replace(".", ":").replace("．", ":")
    if not s:
        return ""
    if ":" in s:
        a, _, b = s.partition(":")
        a, b = a.strip(), b.strip()
        if not a.isdigit() or not b.isdigit():
            return ""
        h, m = int(a), int(b)
    else:
        if not s.isdigit() or len(s) > 4:
            return ""
        if len(s) <= 2:
            h, m = int(s), 0
        else:
            h, m = int(s[:-2]), int(s[-2:])
    if h > 24 or m > 59 or h < 0:
        return ""
    if h == 24 and m != 0:
        return ""
    return f"{h:02d}:{m:02d}"


def to_min(hhmm: str) -> int:
    """`HH:MM` → 从零点起的分钟数。调用前先 norm_hhmm 过一遍。"""
    h, _, m = str(hhmm).partition(":")
    return int(h) * 60 + int(m)


def span_ok(start: str, end: str) -> bool:
    """起止是不是一段说得通的时间：晚于开始、且不跨天。

    ★ 不跨天是故意的：这一页是"某一天的日记"，一条记录跨过零点属于
      第二天的账。真跨天了宁可让它落在两天里，也不要在一条里写 25 小时。
    """
    if not start or not end:
        return False
    a, b = to_min(start), to_min(end)
    return 0 <= a < b <= MINUTE_MAX


def as_datetimes(date: str, start: str, end: str):
    """把 `2026-11-01` + `09:05` / `10:30` 拼成两个 datetime（算账要用）。"""
    base = datetime.strptime(date, "%Y-%m-%d")
    return (base + timedelta(minutes=to_min(start)),
            base + timedelta(minutes=to_min(end)))


# ---------------- 写 ----------------

# 手记的内容上限。和 ui/notes.py 的 200 一样：一行日记写两百字已经很多了，
# 再长那是文章，不是"这段时间在干什么"。
ADD_TEXT_MAX = 200


def _write(data_dir: str, date: str, data: dict) -> None:
    """把整张表落盘。写的时候先写 .tmp 再原子替换 —— 写到一半断电不会留下半个文件。"""
    p = path(data_dir, date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if not data:
        # 一条都不剩了就删文件，别在目录里留一堆 {}
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        return
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)


def save(data_dir: str, date: str, key: str, patch: dict) -> dict:
    """把一条改动并进去，返回这一条改完之后的样子（空 dict = 什么都没改）。

    patch 里认四个键：`del`（真/假）、`s`、`e`、`join`。**逐项合并**，不是整体替换 ——
    先改时间再点删除，删除只加一个 del，时间那条不用重发。

    ★ 碰到 `add` 那条（账本里没有、凭空补的），删除就是**真的把这条抹掉**：
      它没有原始记录可以"藏"，留着 del 标记只会让它一直占着位置却看不见。
      撤销由前端把内容重新发一遍（见 app.js 的 dropEntry）。
    """
    data = load(data_dir, date)
    cur = dict(data.get(key) or {})

    if "del" in patch:
        if patch["del"]:
            if cur.get("add"):
                data.pop(key, None)
                _write(data_dir, date, data)
                return {}
            cur["del"] = 1
        else:
            cur.pop("del", None)
    if "s" in patch and "e" in patch:
        s, e = patch["s"], patch["e"]
        if span_ok(s, e):
            cur["s"], cur["e"] = s, e
    # ★ 「他在表格上亲手改过这一行的时间」—— 一个认得出真假的标记（2026-11-07）。
    #   为什么要它：手记（`{"add": 1, "s": ..., "e": ...}`）的 s/e 同时兼着
    #   两个身份 —— "这条手记覆盖哪一段" 和 "他后来改过时间"。合并两条记录时，
    #   前者不该盖住并入的真实区间（会把手记之外的尾巴裁掉），后者应该盖住。
    #   光看文件分不开，所以真改时间时（op=time）顺手落这一个标记。
    if patch.get("t"):
        cur["t"] = 1
    # 「这两行其实是同一行」—— 用户把一张卡片拖到另一张上面。
    # 只记一句"我归到谁那儿"，不是"删掉一条再造一条"：撤销去掉这句，
    # 两条原样回来，各自的历史一个字节都没动（和 notes 同一个思路）。
    # 空字符串 = 取消合并。
    if "join" in patch:
        j = str(patch.get("join") or "")
        if j and j != key:
            cur["join"] = j
        else:
            cur.pop("join", None)
    # 合并那一刻如果"落到的那条"本来就有一句他改过的话，那句会被写成合并后的正文；
    # 这里顺手记下原来那句，撤销好放回去。只在真的写过时才留这个键。
    if "note_was" in patch:
        nw = str(patch.get("note_was") or "")
        if nw:
            cur["note_was"] = nw
        else:
            cur.pop("note_was", None)
    if not cur:
        data.pop(key, None)
    else:
        data[key] = cur

    _write(data_dir, date, data)
    return cur


def clean_text(text) -> str:
    """手记的正文：连续空白压成一个空格，掐头去尾，超长截断。"""
    s = " ".join(str(text or "").split())
    return s[:ADD_TEXT_MAX]


def add(data_dir: str, date: str, key: str, start: str, end: str, text) -> dict:
    """凭空补一条记录（账本里没有这一条，所以它只有这里存着）。

    `s` / `e` 和改时间用的是同一对字段，所以：
      · 补一条之后又想改它的时间 → 还是走 save(..., {"s","e"})，自然合并；
      · _account 读它的时候，和"改过时间的那一行"走同一个口径。
    返回这条记录；时间说不通就返回空 dict（调用方负责先校验）。

    ★ `t`（「他改过这一行的时间」）要接着传下去：只改正文不该抹掉"时间改过"
      这件事，否则改一次文案，合并时它自己的那段又开始盖住别人。起点终点
      真的动了，才算改过时间。
    """
    if not span_ok(start, end):
        return {}
    body = clean_text(text)
    if not body:
        return {}
    data = load(data_dir, date)
    old = data.get(key) or {}
    data[key] = {"add": 1, "s": start, "e": end, "text": body}
    if old.get("t") or (old.get("add") and (old.get("s"), old.get("e")) != (start, end)):
        data[key]["t"] = 1
    _write(data_dir, date, data)
    return data[key]
