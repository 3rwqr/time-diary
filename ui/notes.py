"""用户自己给「干了啥」写的补充说明。

为什么**不直接改** `data/*.jsonl`：
1. 那是采集器写的账本。对账、封口、丢重复都会把整个文件重写一遍
   （`store.write_day` 是写临时文件再 `os.replace`），用户塞进去的字会被覆盖掉。
2. 原始记录代表"机器看到的"，用户改的是"人想说的"。混在一起，以后就分不清
   哪句是自动生成的、哪句是人补的 —— 而这两件事的可信度完全不同。

所以另开一张表：`data/notes/<日期>.json`，形如

    {"740e5cc2044d": "在写时间日记的每日汇总", ...}

键就是**那一行第一条原始记录的 `sid`**。sid 是 `md5(exe|start)`，同一条记录
在重启、对账之后都不变，所以用户的补充能一直挂在这一行上。

ActivityWatch 的分类/标签也是这么分开存的：规则独立于事件，事件不动。
"""

import json
import os

MAX_CHARS = 200        # 一行就那么大地方。2026-10-31 从 120 放宽到 200：
                       # 现在「干了啥」是整句可改（程序名 + 具体内容一起），
                       # 120 太窄，改着改着自己写的话就被砍掉了。

# 总结区那一句。它不是某一条记录，是「这一天」自己的话，所以用一个不可能和
# sid 撞车的键名（sid 是 md5 的十六进制，永远不会有下划线开头）。
# 仍然存在同一张表里：一天一个文件，机器看到的和你写的都在这，一起备份一起删。
SUMMARY_KEY = "__summary__"
SUMMARY_CHARS = 400    # 一天一句，比一行宽一点：400 字已经是一小段了


def path(data_dir: str, date: str) -> str:
    return os.path.join(data_dir, "notes", f"{date}.json")


def load(data_dir: str, date: str) -> dict:
    """读某天的补充说明。文件不在、坏了，都当"没有"。"""
    p = path(data_dir, date)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k and v}


def limit_for(key: str) -> int:
    """每个键能写多长。总结是一天一句，给得比单行宽"""
    return SUMMARY_CHARS if key == SUMMARY_KEY else MAX_CHARS


def clean(text: str, limit: int = MAX_CHARS) -> str:
    """把用户输入压成一行。

    换行必须去掉：每条记录的那一格是单行的，多行会把版式顶开
    （坑 45 踩过一次）。空格连续也压成一个，中英文那一堆全角空格一起处理。
    """
    text = (text or "").replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    return text[:limit]


def save(data_dir: str, date: str, key: str, text: str) -> str:
    """写入一条补充说明。返回真正存下来的内容（空字符串 = 已经删掉）。

    写空 = 撤销用户的修改，回到自动生成的那句话。
    """
    text = clean(text, limit_for(key))
    data = load(data_dir, date)
    if text:
        data[key] = text
    else:
        data.pop(key, None)

    p = path(data_dir, date)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if not data:
        # 一条都不剩了就把文件删掉，别在目录里留一堆 {}
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        return text
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)          # 原子替换：写到一半断电也不会留下半个文件
    return text
