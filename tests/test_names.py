# -*- coding: utf-8 -*-
"""程序取名的自测：名字对不对、改名能不能回溯、词库有没有被写坏。

    python tests/test_names.py

为什么要有这一支：取名散在三处 —— collector/recorder.py 记录时算一次、
ui/server.py 读数据时按名字表再算一次、naming/detail.py 拿 app 名判断
「标题是不是就是程序名」。三处任意两处不一致，症状都是"同一个程序两个名字"
或者"卡片上同一件事写了两遍"，而且都是翻历史才看得见，很难现场发现。

★ 全部用临时造的假词库、假路径。真实 names/ 里装的是「这台机器上装了什么」，
  属于个人数据（按 .gitignore 不进仓库），测试去读它就等于把初始化环境写进断言 ——
  别人 clone 下来、或者在 GitHub Actions 上跑，必然挂（见交接单坑 283）。
  这一支要测的是「规则对不对」，不是「我本机有什么」。

测什么：
  一 通用目录名黑名单：program 这类词不能再被当成程序名
  二 从安装路径往上找名字：跳过黑名单，找到像人话的那一层
  三 采集时（NameResolver）和读数据时（renamed）两边算出来必须一样
  四 改名的优先级：overrides > 词典 > 原样
  五 词库文件本身没写坏（JSON 合法、没有空值、键都规范化过）
  六 几个反例：本来就叫本名的软件不许被改成"动作式"名字
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from naming.resolver import NameResolver, GENERIC_DIRS, normalize_exe  # noqa: E402
import ui.server as server  # noqa: E402

OK = 0


def ck(name, cond, extra=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}  {extra}")
        raise SystemExit(f"挂了：{name}")


# ── 假词库：只放三条，够测「词典命中」和「词典没命中、去翻目录」两种路 ──
TMP = tempfile.mkdtemp(prefix="td-names-")
NDIR = os.path.join(TMP, "names")
os.makedirs(NDIR, exist_ok=True)
with open(os.path.join(NDIR, "dictionary.json"), "w", encoding="utf-8") as f:
    json.dump({
        "_说明": "测试用假词库（真词库是他的个人数据，不进仓库）",
        "map": {
            "downloadtool": "下载工具A",     # exe 名能直接查到
            "playerb": "播放器B",
        },
    }, f, ensure_ascii=False, indent=1)

R = NameResolver(NDIR)


print("\n【一】通用目录名：program 这类词不能再当程序名")
ck("黑名单里有 program", "program" in GENERIC_DIRS)
ck("黑名单里有 programs", "programs" in GENERIC_DIRS)
ck("黑名单里有 app", "app" in GENERIC_DIRS)
ck("黑名单里有 runtime / libs / plugins",
   all(w in GENERIC_DIRS for w in ("runtime", "libs", "plugins")))

# 从安装目录往上找名字（换机器也能测）：目录名是黑名单里的词就得跳过，
# 一直爬到第一个「像程序名」的目录。真实踩到过的是
# 「…\<名字>\Thunder\Program\Thunder.exe」被整张表写成 Program。
CASES = [
    # (期望显示名, exe 路径, 期望来源) —— 三条路各一条
    ("下载工具A", r"C:\apps\下载工具A\Tool\Program\Tool.exe", "目录"),
    ("播放器B",   r"C:\apps\PlayerB\app\PlayerB.exe",         "词典"),
    ("Widget",    r"C:\tools\Widget.exe",                    "文件名"),
]

print("\n【二】exe → 人话：词典命中就直接用，没命中就跳过黑名单往上翻")
for want, exe, src in CASES:
    got, got_src = R.resolve(exe, "")
    ck(f"{os.path.basename(exe)} → {want}（来源 {got_src}）",
       got == want and got_src == src, f"实际是「{got}」/「{got_src}」")

print("\n【三】记录时和读数据时，两边算出来必须一样")
# 这一节是整支测试的理由：两处各算一遍，一旦分叉就是「同一个程序两个名字」。
# 两处都得指向假词库 —— renamed() 用的是模块级的 DICT_PATH，不归 names_path 管。
server.names_path = lambda cfg: NDIR
server.DICT_PATH = os.path.join(NDIR, "dictionary.json")
server._OV_CACHE["mtime"] = -1.0
server._DICT_CACHE["mtime"] = -1.0
for want, exe, src in CASES:
    rec, _s = R.resolve(exe, "")                # 采集器写进 jsonl 的那个
    if src == "词典":
        # 词典命中的，读历史时应当能算出一模一样的名字
        rd = server.renamed(exe, "（老名字）")
        ck(f"{want}：记录时={rec} 读历史时={rd}", rec == rd, f"{rec} ≠ {rd}")
    else:
        # 目录名 / 文件名推出来的，靠的是采集时写进 jsonl 的 app 字段。
        # renamed() 手里只有「路径 + 当时那个名字」，它不翻目录 —— 传进去就该原样出来。
        rd = server.renamed(exe, rec)
        ck(f"{want}：采集结果传进读数据那一层不会被改掉", rd == rec, f"{rec} → {rd}")

print("\n【四】改名的优先级：overrides > 词典 > 原样")
# ★ 这一节原来直接读本机的 names/overrides.json，可那份是个人数据、
#   按 .gitignore 不进仓库 —— 于是在干净的 clone 上这里必然挂。
#   改成自己造一份。要测的是「优先级对不对」，不是「我本机改过什么」。
# 故意让 playerb 同时出现在两张表里 —— 这才是「优先级」要测的东西：
# 同一个程序，词库说它叫「播放器B」，他亲手改成了「我改过的名字」，后者必须赢。
with open(os.path.join(NDIR, "overrides.json"), "w", encoding="utf-8") as f:
    json.dump({"playerb": "我改过的名字", "widget": "也改过"}, f, ensure_ascii=False)
server.OVERRIDE_PATH = os.path.join(NDIR, "overrides.json")
server._OV_CACHE["mtime"] = -1.0

ck("两张表都有时，overrides 赢（他亲手指定的压过内置词库）",
   server.renamed(r"C:\apps\PlayerB\app\PlayerB.exe", "旧名字") == "我改过的名字")
ck("只在词典里的，仍按词典来（overrides 里别的键不该影响它）",
   server.renamed(r"C:\apps\DownloadTool\Program\DownloadTool.exe", "旧名字")
   == "下载工具A")
ck("overrides 命中时，exe 名直接生效",
   server.renamed(r"C:\tools\Widget.exe", "旧名字") == "也改过")
ck("两张表都没有 → 原样返回，不许瞎猜",
   server.renamed(r"C:\x\某不知名程序\foobar.exe", "foobar") == "foobar")
ck("exe 为空 / 路径为空 → 原样返回（合并行会走到这里）",
   server.renamed("", "下载工具A、播放器B来回切") == "下载工具A、播放器B来回切")

print("\n【五】词库文件本身没写坏")
# 这里读的是仓库里那份（发布版会是示例词库），只校验结构，不断言具体条目 ——
# 条目内容是他自己的软件清单，测它就等于把环境写进断言。
DICT_PATH = os.path.join(ROOT, "names", "dictionary.json")
if os.path.exists(DICT_PATH):
    DICT = json.load(open(DICT_PATH, encoding="utf-8"))["map"]
    ck("顶层有 map", isinstance(DICT, dict) and bool(DICT))
    ck("没有空值", all(isinstance(v, str) and v.strip() for v in DICT.values()))
    ck("键都是规范化过的（小写、无空格、无 .exe）",
       all(k == normalize_exe(k) for k in DICT))
    ck("值里没有前后空格", all(v == v.strip() for v in DICT.values()))
else:
    print("  - 没有 names/dictionary.json，跳过（首次运行时它还不存在）")

print("\n【六】反例：本来就叫本名的，不许改成「动作式」")
# 为什么：naming/detail.py 要靠「app 名和窗口标题是不是同一个东西」来判断
# 这条标题有没有带来新信息（见 _same_thing）。把 Snipaste 改成「截图」之后，
# 标题「Snipaste」就不再被认成"等于程序名"，于是 detail 返回「Snipaste」，
# 卡片上变成「截图，Snipaste」—— 同一件事写了两遍。
# 这里用的是软件本名（谁的机器上都一样），不含个人信息。
# ★ 2026-12-12 补一句：现在"自己改名"这条路是安全的 —— ui/server.py 的
#   pick_details 会把他亲手定过名的程序的**纯英文标题**收起来（见 test_names_ask
#   第七节）。这里测的是 detail() 这一层的行为，它没变，也不该变：
#   别的入口还在用它，判"这条标题有没有新信息"的规矩只能有一处。
import naming.detail as D  # noqa: E402
ck("本名对得上标题时，detail 判为「没新信息」（返回空）",
   D.detail("Snipaste", "Snipaste") == "")
ck("改成「截图」后，同一条标题就被当成新内容了 —— 这就是不能改的原因",
   D.detail("截图", "Snipaste") == "Snipaste")
ck("Snipaste 现在仍是本名（走文件名那一支）",
   R.resolve(r"C:\Program Files\Snipaste\Snipaste.exe", "")[0] == "Snipaste")
ck("WinRAR 也保持本名",
   R.resolve(r"C:\Program Files\WinRAR\WinRAR.exe", "")[0] == "WinRAR")
ck("cmd 也保持本名",
   R.resolve(r"C:\Windows\System32\cmd.exe", "")[0] in ("cmd", "Cmd"))

print()
print(f"全部通过（共 {OK} 项）")
