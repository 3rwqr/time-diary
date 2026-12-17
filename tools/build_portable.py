"""打一个 Windows 便携版：源码 + 官方「嵌入式 Python」，解压就能跑，不用装环境。

为什么这么做，而不是编译成单个 exe：
  这个程序是三个进程 —— 托盘（tray.py）派出「采集器」和「网页服务器」两个子进程，
  子进程是用 `sys.executable` + 脚本路径启动的。编译成 exe 以后 `sys.executable`
  就是那个 exe 本身，子进程会变成「再开一个托盘」，无限套娃。
  要让 exe 版能跑，得给三个角色各编一个 exe，再改所有 ROOT 的算法（exe 版的
  根目录在 _MEIPASS 里，data 会被塞进 _internal，用户找不到自己的记录）。
  而「嵌入式 Python + 源码」这条路：代码一行都不用改，路径全在文件夹里，
  记录、配置、词库都看得见摸得着，打包体积还更小。

用法（在网络能通 python.org 的机器上跑一次即可，之后离线可重复）：
    python tools/build_portable.py
    python tools/build_portable.py --python-zip D:\\cache\\python-3.13.14-embed-amd64.zip
    python tools/build_portable.py --out D:\\dist --no-zip

产物：
    <out>/时间日记-<版本>-便携版/          ← 文件夹形态（可直接运行）
    <out>/时间日记-<版本>-便携版.zip       ← 发给别人的那个
"""

import argparse
import os
import shutil
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 打进便携版的 Python 版本。要和源码实际支持的版本对得上（README 写的是 3.11+）。
PY_VER = "3.13.14"
PY_URL = f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip"

# 不进便携版的东西：
#   tests/docs/images  给开发者和仓库看的，跑起来用不到
#   data/logs/config.json/overrides.json  用户自己的记录和设置，绝不能打进去
#   publish_github.py  发布脚本，跟使用者无关
EXCLUDE_DIRS = {".git", ".github", "__pycache__", "data", "logs", "tests",
                "node_modules", ".idea", ".vscode"}
EXCLUDE_FILES = {"config/config.json", "names/overrides.json", "names/unknown.json",
                 "tools/publish_github.py", "tools/build_portable.py"}
EXCLUDE_SUFFIX = (".pyc", ".pyo")

README_TXT = """时间日记 便携版 {ver}
========================

这个文件夹里已经带了一份 Python，**不用装任何东西**，也不联网。

怎么用
------
1. 先把压缩包整个解压出来，放到一个固定的地方（比如 D:\\时间日记）。
   不要在压缩包里面直接双击 —— 那样每次都要重新解压，记录会丢。
2. 双击「启动.bat」。
   不会留黑窗口，右下角托盘出现一个钟表图标，就说明开始记了。
3. 左键点托盘图标 = 打开界面；右键 = 退出。
4. 想让它开机自动记：右键托盘图标 → 设置 → 开机自启。

第一次打开界面会是空的 —— 它从「现在」开始记，不翻以前的账。

数据在哪（都在这个文件夹里）
--------------------------
data\\                 每天一个 .jsonl，纯文本，记事本能打开
logs\\                 日志，出问题先看这里的 tray.log
config\\config.json     所有设置：端口、几点算一天、要不要用模型写日记……
names\\dictionary.json  程序名 → 中文说法 的对照表，照格式自己加

整个文件夹就是全部。备份、换电脑，把它拷走就行。

几点注意
--------
· 第一次运行会自己生成 config\\config.json，之后不会再覆盖，放心改。
· 更新版本：先右键托盘 → 退出，再把新的压缩包解压覆盖到这个文件夹；
  **不要删 data\\ 和 config\\**，那是你的记录和设置。
· 只支持 Windows 10 / 11，64 位。
· 程序靠读「当前窗口标题」来知道你干了啥。以管理员身份运行的程序，
  普通权限读不到它的窗口事件 —— 这是 Windows 的限制，不是程序的问题。
· 界面是用 Edge 的「应用窗口」模式打开的，所以系统里最好有 Edge
  （Win10/11 默认都有）。没有也能用，只是会退化成普通浏览器标签页。

更多说明见 docs\\说明.md（用记事本或浏览器打开都行）。
"""


def version() -> str:
    try:
        with open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8") as f:
            return f.read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def ensure_python_zip(path: str) -> str:
    """拿到官方嵌入式 Python 的 zip。没有就下。"""
    if os.path.isfile(path):
        print(f"用现成的 Python 包：{path}")
        return path
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    print(f"下载 {PY_URL}")
    tmp = path + ".part"
    with urllib.request.urlopen(PY_URL, timeout=180) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(tmp, path)
    print(f"下载完成：{os.path.getsize(path) / 1048576:.1f} MB")
    return path


def copy_sources(dst: str) -> int:
    """把仓库里该带上的文件复制过去，返回文件数。"""
    n = 0
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = os.path.relpath(dirpath, ROOT).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""
        # 顶层排除
        if not rel_dir:
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        else:
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        # docs 只要 md，不要截图（省 1MB，图片在 GitHub 上看）
        if rel_dir == "docs":
            filenames = [f for f in filenames if f.lower().endswith(".md")]
            dirnames[:] = [d for d in dirnames if d != "images"]
        for fn in filenames:
            rel = f"{rel_dir}/{fn}" if rel_dir else fn
            if rel in EXCLUDE_FILES or fn.endswith(EXCLUDE_SUFFIX):
                continue
            src = os.path.join(dirpath, fn)
            out = os.path.join(dst, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)
            n += 1
    return n


def install_python(dst: str, py_zip: str) -> None:
    """解压嵌入式 Python 到 dst/python，并让它能 import 上一级的源码。"""
    pydir = os.path.join(dst, "python")
    os.makedirs(pydir, exist_ok=True)
    with zipfile.ZipFile(py_zip) as z:
        z.extractall(pydir)

    # ._pth 是嵌入式版独有的「路径清单」：文件里写什么，sys.path 就是什么。
    # 默认只有 python313.zip 和「.」（python 自己那层）；源码在上一层，
    # 所以补一行 ".."，否则 `import ui.server` 找不到。
    pth = None
    for fn in os.listdir(pydir):
        if fn.endswith("._pth"):
            pth = os.path.join(pydir, fn)
            break
    if not pth:
        raise SystemExit("没找到 ._pth —— 这个 zip 不像官方的嵌入式包")
    with open(pth, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    if ".." not in lines:
        lines.append("..")
    with open(pth, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"已写 {os.path.basename(pth)}：{' | '.join(lines)}")


def write_readme(dst: str, ver: str) -> None:
    p = os.path.join(dst, "使用说明.txt")
    # UTF-8 带 BOM：老版记事本也能正确认出中文
    with open(p, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(README_TXT.format(ver=ver))


def make_zip(folder: str, zip_path: str) -> None:
    if os.path.exists(zip_path):
        os.remove(zip_path)
    base = os.path.dirname(folder)
    name = os.path.basename(folder)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for dirpath, dirnames, filenames in os.walk(folder):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, base).replace("\\", "/")
                z.write(full, rel)
    print(f"压缩包：{zip_path}  {os.path.getsize(zip_path) / 1048576:.1f} MB")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "dist"))
    ap.add_argument("--python-zip", default=os.path.join(
        os.path.dirname(ROOT), "dist", f"python-{PY_VER}-embed-amd64.zip"))
    ap.add_argument("--no-zip", action="store_true")
    args = ap.parse_args()

    ver = version()
    folder = os.path.join(args.out, f"时间日记-{ver}-便携版")
    if os.path.exists(folder):
        print(f"清掉旧的：{folder}")
        shutil.rmtree(folder)
    os.makedirs(folder, exist_ok=True)

    n = copy_sources(folder)
    print(f"源码：{n} 个文件")
    py_zip = ensure_python_zip(args.python_zip)
    install_python(folder, py_zip)
    write_readme(folder, ver)

    total = sum(os.path.getsize(os.path.join(d, f))
                for d, _, fs in os.walk(folder) for f in fs)
    print(f"文件夹总大小：{total / 1048576:.1f} MB")
    print(f"输出目录：{folder}")
    if not args.no_zip:
        make_zip(folder, folder + ".zip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
