# -*- coding: utf-8 -*-
"""把「名字表」指向一份临时假词库 —— 给其他测试 import 用。

    import _fixture_names
    _fixture_names.install()

为什么要有这个：`names/dictionary.json` 和 `names/programs.json` 里装的是
**这台机器上装了什么**（他玩哪些游戏、用什么软件），属于个人数据，按 .gitignore
不进仓库。可测试一路都在用它 —— 别人 clone 下来、或者在 GitHub Actions 上跑，
`resolve()` 查不到条目，名字就退回 exe 名，整片断言全红，而代码其实没坏。
（见交接单坑 283：当时就是这么红的。）

所以测试自己造一份：键是通用的（videoa / gamea 这种），值是中性中文。
要测的是「规则对不对」，不是「他本机有什么」。

★ 只在测试进程里改模块变量，不影响生产行为。
"""
import json
import os
import tempfile

# 词库：exe 键 → 日记里那句话（带动词，读起来像在讲人干了啥）
DICT = {
    "msedge": "用Edge上网",
    "videoa": "看视频",
    "videob": "看番",
    "gamea": "玩单机游戏",
    "gameb": "玩肉鸽游戏",
}

# 程序本名：exe 键 → 进程自己叫什么（搜索页按它分块）
PROGRAMS = {
    "msedge": "Edge",
    "videoa": "视频站",
    "videob": "番剧站",
    "gamea": "单机游戏",
    "gameb": "肉鸽游戏",
    "videoapp": "短视频",
    # 同一个程序的两个 exe（原版 / 加强版）指向同一个名字 —— 搜索页靠这个合并
    "gamec": "策略游戏",
    "gamecdeluxe": "策略游戏",
}

_dir = None


def install(extra_dict=None, extra_programs=None):
    """造一份假名字表并让 ui.server / ui.sessions 都指向它。返回目录。"""
    global _dir
    import ui.server as server
    import ui.sessions as sess

    _dir = tempfile.mkdtemp(prefix="td-names-fix-")
    d = dict(DICT)
    d.update(extra_dict or {})
    p = dict(PROGRAMS)
    p.update(extra_programs or {})

    with open(os.path.join(_dir, "dictionary.json"), "w", encoding="utf-8") as f:
        json.dump({"_说明": "测试用假词库", "map": d}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(_dir, "programs.json"), "w", encoding="utf-8") as f:
        json.dump({"_说明": "测试用假程序表", "map": p}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(_dir, "overrides.json"), "w", encoding="utf-8") as f:
        json.dump({}, f, ensure_ascii=False)

    server.DICT_PATH = os.path.join(_dir, "dictionary.json")
    server.OVERRIDE_PATH = os.path.join(_dir, "overrides.json")
    server.names_path = lambda cfg: _dir
    server._DICT_CACHE["mtime"] = -1.0
    server._OV_CACHE["mtime"] = -1.0

    sess.PROGRAM_PATH = os.path.join(_dir, "programs.json")
    sess._PROG_CACHE["mtime"] = -1.0
    return _dir
