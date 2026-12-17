# -*- coding: utf-8 -*-
"""英文名改中文的自测：该问谁、改完存哪、说过不改的还问不问。

    python tests/test_names_ask.py

为什么要有这一支（2026-12-12，用户第六十八轮）：
    这个功能的后果比它看起来大 —— 它写的是 `names/overrides.json`，
    而那张表**采集和读数据两边都在查**。写歪一行的症状是"整个程序的名字
    变成了另一句话"，历史记录一起变，而且他不会知道是哪一步坏的。
    所以这里把三条边界钉住：
      ① 什么算"还是英文"（判错了就是天天问同一批名字，或者该问的不问）
      ② 新名字合不合格（不许存空、不许存英文 —— 那就白改了）
      ③ "以后不问"存哪儿、改名之后那条拒绝要不要撤

★ 全程在一个临时目录里跑：绝不碰真的 names/overrides.json。
  那一份是他亲手定的名字，测试写坏一次就是"肉鸽游戏变回英文"。
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.names as N            # noqa: E402
import ui.server as server      # noqa: E402

OK = 0


def ck(name, cond, extra=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}  {extra}")
        raise SystemExit(f"挂了：{name}")


print("\n【一】什么算「还是英文」")
ck("纯英文要问", N.is_english("steam"))
ck("全大写也要问", N.is_english("WIZTREE"))
ck("中英混的不问（已经有汉字了）", not N.is_english("逛Steam"))
ck("整句中文不问", not N.is_english("玩某游戏"))
ck("纯数字不问（那不是名字）", not N.is_english("12345"))
ck("符号不问", not N.is_english("（未知）"))
ck("空的自然不问", not N.is_english(""))

print("\n【二】他填的新名字：不合格的不许存")
ck("正常中文名", N.clean_name("玩某游戏") == "玩某游戏")
ck("两边空白会被剪掉", N.clean_name("  看番  ") == "看番")
ck("中间多余空白压成一个", N.clean_name("玩  某某") == "玩 某某")
ck("纯英文 → 不收（那等于没改）", N.clean_name("Some Game Title") == "")
ck("空的 → 不收", N.clean_name("   ") == "")
ck("太长 → 不收（%d 字上限）" % N.NAME_MAX,
   N.clean_name("玩" * (N.NAME_MAX + 1)) == "")
ck("换行会被压成空格（粘贴进来的一句话不该撑成两行）",
   N.clean_name("玩影\n之刃") == "玩影 之刃")
ck("正好 %d 字 → 收" % N.NAME_MAX, N.clean_name("玩" * N.NAME_MAX) != "")

print("\n【三】该问哪几个：按 exe 聚合，决定过的不问")
items = [
    # 同一天走了三段，前两段是同一个程序
    {"key": "gamex", "name": "steam", "sec": 1800, "exe": "game.exe",
     "title": "Some Game Title", "start": "13:06", "end": "13:26", "next": False},
    {"key": "gamex", "name": "steam", "sec": 7200, "exe": "game.exe",
     "title": "Some Game Title", "start": "22:12", "end": "00:50", "next": True},
    {"key": "wiztree", "name": "WizTree", "sec": 300, "exe": "WizTree64.exe",
     "title": "[C:] - WizTree", "start": "09:00", "end": "09:05", "next": False},
    {"key": "videoa", "name": "看视频", "sec": 9000, "exe": "视频站.exe",
     "title": "某视频", "start": "10:00", "end": "12:30", "next": False},
]
got = N.pending(items, decided=set())
ck("中文名的那个不出现", [x["key"] for x in got] == ["gamex", "wiztree"], got)
gamex = got[0]
ck("同一程序的几段合成一个", gamex["n"] == 2)
ck("时长是各段相加", gamex["sec"] == 9000)
ck("卡片上画最长的那一段（22:12 → 00:50）",
   (gamex["start"], gamex["end"], gamex["next"]) == ("22:12", "00:50", True))
ck("例句留着，方便他想起来是什么", gamex["sample"] == "Some Game Title")
ck("按用时从长到短排（长的是 game，不是 5 分钟的 WizTree）",
   [x["sec"] for x in got] == sorted([x["sec"] for x in got], reverse=True))

ck("改过名的键不再问", [x["key"] for x in N.pending(items, {"gamex"})] == ["wiztree"])
ck("说过不改的键也不再问", [x["key"] for x in N.pending(items, {"wiztree"})] == ["gamex"])
ck("决定过两个就一个不问", N.pending(items, {"gamex", "wiztree"}) == [])
ck("没有 exe 键的记录不问（查不到是哪个程序，改了也没地方存）",
   N.pending([{"key": "", "name": "foo", "sec": 60}], set()) == [])
ck("例句等于名字本身时不当例句（写一遍是废话）",
   N.pending([{"key": "x1", "name": "Foo", "sec": 60, "title": "foo"}], set())[0]["sample"] == "")

print("\n【四】改名：写进 overrides，历史一起变")
TMP = tempfile.mkdtemp(prefix="td-names-")
try:
    ndir = os.path.join(TMP, "names")
    os.makedirs(ndir)
    with open(os.path.join(ndir, "overrides.json"), "w", encoding="utf-8") as f:
        json.dump({"gameb": "玩肉鸽游戏"}, f, ensure_ascii=False)

    ck("存之前：只有原来那一条", N.load_overrides(ndir) == {"gameb": "玩肉鸽游戏"})
    got_name = N.save_alias(ndir, "gamex", "玩某游戏")
    ck("存进去的就是他写的", got_name == "玩某游戏")
    table = N.load_overrides(ndir)
    ck("新的一条在表里", table.get("gamex") == "玩某游戏")
    ck("旧的一条没被冲掉（整表重写最容易犯这个错）",
       table.get("gameb") == "玩肉鸽游戏")
    with open(os.path.join(ndir, "overrides.json"), encoding="utf-8") as f:
        on_disk = json.load(f)
    ck("真写到了磁盘上（不是只改了内存）", on_disk.get("gamex") == "玩某游戏")
    ck("表里没有 .tmp 残留", not os.path.exists(os.path.join(ndir, "overrides.json.tmp")))

    try:
        N.save_alias(ndir, "gamex", "Some Game Title")
        ck("纯英文名要被拦住", False)
    except ValueError as e:
        ck("纯英文名要被拦住", "汉字" in str(e))
    try:
        N.save_alias(ndir, "", "看番")
        ck("没有键要被拦住", False)
    except ValueError:
        ck("没有键要被拦住", True)

    print("\n【五】「以后不问」：另存一张表，改名时撤掉")
    N.ignore(ndir, "wiztree", "2026-12-11")
    ck("进了 skip 表", N.load_skip(ndir).get("wiztree") == "2026-12-11")
    ck("skip 表里带说明（下次他自己打开文件能看懂）",
       "_说明" in open(os.path.join(ndir, "skip.json"), encoding="utf-8").read())
    N.ignore(ndir, "snipaste")
    ck("再说一个也行", set(N.load_skip(ndir)) == {"wiztree", "snipaste"})
    ck("拒绝过的键，pending 里不再出现",
       [x["key"] for x in N.pending(items, set(N.load_skip(ndir)))] == ["gamex"])

    N.save_alias(ndir, "wiztree", "看磁盘")
    ck("先说不改、后又改名：skip 里那条要撤掉",
       "wiztree" not in N.load_skip(ndir))
    ck("名字照旧存进去了", N.load_overrides(ndir).get("wiztree") == "看磁盘")

    N.unignore(ndir, "snipaste")
    ck("手动撤销也行", "snipaste" not in N.load_skip(ndir))

    print("\n【六】这一天问过没有")
    data = os.path.join(TMP, "data")
    ck("没问过时是空的", N.load_state(data, "2026-12-11")["asked"] is False)
    N.patch_state(data, "2026-12-11", asked=True, saved=1)
    st = N.load_state(data, "2026-12-11")
    ck("问过就记下（关掉再开不再自动弹）", st["asked"] is True)
    ck("改了几个也记着", st["saved"] == 1)
    ck("只影响这一天", N.load_state(data, "2026-12-12")["asked"] is False)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\n【七】改完名字，那个程序的英文窗口标题不再挂一遍")
# 为什么：截图里那一行是「steam，Some Game Title」—— 前一半是目录名（错），
# 后一半是游戏窗口标题（对，也是英文）。只改前一半，后半串还挂在那儿。
orig = server._overrides
try:
    server._overrides = lambda: {"gamex": "某游戏中文名"}      # 不带"玩"，难得见到真分支
    ck("改过名的程序：纯英文标题收起来",
       server.pick_details("某游戏中文名", ["Some Game Title"], "gamex") == [])
    ck("中文标题照留（那是真内容）",
       server.pick_details("某游戏中文名", ["Some Game Title", "第三章 无归"], "gamex")
       == ["第三章 无归"])
    ck("没改过名的程序不受影响（词典里的不算）",
       server.pick_details("steam", ["Some Game Title"], "steam2")
       == ["Some Game Title"])
    server._overrides = lambda: {"gamex": "玩某游戏"}
    ck("叫「玩XX」的游戏本来就不显示标题",
       server.pick_details("玩某游戏", ["Some Game Title"], "gamex") == [])
finally:
    server._overrides = orig

print()
print(f"全部通过（共 {OK} 项）")
