"""存储层：一天一个文件，纯文本 JSON 行，不依赖任何数据库。

为什么不用数据库：
几年后 SQLite 的版本、软件本体、操作系统都可能变了，但一个 .jsonl 文本文件
用记事本就能打开。这是「几年后还能翻」的底线。

文件位置：<data_dir>/2026-10-28.jsonl
每行一条记录：
  {"exe":"...","app":"刷短视频","title":"短视频","start":"...","end":"...","last":"...","src":"词典"}
"""

import json
import os
import tempfile


def day_path(data_dir: str, date_str: str) -> str:
    return os.path.join(data_dir, f"{date_str}.jsonl")


def read_day(data_dir: str, date_str: str) -> list:
    path = day_path(data_dir, date_str)
    if not os.path.exists(path):
        return []
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    return out


def write_day(data_dir: str, date_str: str, sessions: list) -> None:
    """整文件重写。一天只有几十到几百行，重写成本可以忽略。"""
    os.makedirs(data_dir, exist_ok=True)
    path = day_path(data_dir, date_str)
    sessions = sorted(sessions, key=lambda s: s.get("start", ""))
    tmp_fd, tmp_path = tempfile.mkstemp(dir=data_dir, suffix=".tmp")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as f:
            for s in sessions:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def read_range(data_dir: str, date_strings) -> dict:
    """给界面用：一次取多天。"""
    return {d: read_day(data_dir, d) for d in date_strings}


def _key(s: dict) -> str:
    """一条记录的身份。有 sid 用 sid，老数据没有 sid 就用「开始时刻 + 程序」凑一个。"""
    if s.get("sid"):
        return s["sid"]
    return f"{s.get('start', '')}|{s.get('exe', '')}"


def merge_day(data_dir: str, date_str: str, sessions: list) -> None:
    """把新记录并进当天文件，而不是把整个文件擦掉重写。

    为什么不能直接覆盖：采集器内存里只装着「今天的 + 正在开着的」。
    如果直接覆盖，文件里那些已经结束、已经不在内存里的记录就全没了。
    所以先读旧的，按身份逐条覆盖，再整体写回。

    同一条记录（同一个 sid）后来有更新（比如补上了结束时间），会顶掉旧的。
    """
    merged = {_key(s): s for s in read_day(data_dir, date_str)}
    for s in sessions:
        merged[_key(s)] = s
    write_day(data_dir, date_str, list(merged.values()))


def drop_sids(data_dir: str, date_str: str, sids) -> int:
    """从当天文件里删掉指定的几条记录，返回真的删了几条。

    ★ 什么时候需要它（2026-10-29 实测出来的）

      界面要显示「进行中」，所以窗口活满门槛时就会提前转正并写进文件
      （end 为 null）。转正用的是「现在 - 开始」，它并不知道窗口是不是
      真的还开着。万一关闭事件丢了，对账时只能用「最后看见」封口，
      真实时长可能只有几秒 —— 但这条已经写进文件了。

      这时候光把内存里的 promoted 改回 False 不够，文件里那份还在，
      所以必须按 sid 精确删掉。
    """
    sids = {s for s in sids if s}
    if not sids:
        return 0
    rows = read_day(data_dir, date_str)
    kept = [s for s in rows if _key(s) not in sids]
    removed = len(rows) - len(kept)
    if removed:
        write_day(data_dir, date_str, kept)
    return removed
