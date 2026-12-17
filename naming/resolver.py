"""把 exe 翻译成人话名字。全部本地规则，不联网、不用 AI。

优先级（从高到低）：
  1. overrides.json —— 你自己改过的名字，永远最高
  2. dictionary.json —— 内置词库
  3. 安装目录名（跳过与程序名相同的目录、跳过通用目录）
  4. exe 名字清洗后的结果
  5. 认不出来 → 原样返回，并在 unknown.json 里留一条，等你改名

为什么不用 AI：这三步是「查表 + 清洗」，结果是确定的。同一个程序永远同一个名字，
几年后翻看才不会一会儿「玩单机游戏」一会儿「体验《单机游戏：狂猎》」。
"""

import json
import os
import re

GENERIC_DIRS = {
    "programs", "program files", "program files (x86)", "programdata", "app", "apps",
    "bin", "x64", "x86", "application", "current", "versions", "version", "resources",
    "dist", "release", "debug", "build", "client", "launcher", "system", "system32",
    "syswow64", "common files", "users", "windows", "appdata", "local", "roaming",
    "software", "data", "cache", "temp", "systemapps", "windowsapps",
    # ★ 2026-11-04 补的一批。漏掉 "program" 的后果是实打实的：迅雷装在
    #   F:\Cloud Storage\迅雷\Thunder\Program\Thunder.exe，exe 名查不到词典，
    #   往上找名字时第一个就撞上 Program —— 于是整张表上写着「Program」，
    #   用户看了六个「Program」，不知道是什么。补上之后它会继续爬到「迅雷」。
    #   下面这些是同一类：库里能当容器名、但当不了程序名的词。
    "program", "plugins", "plugin", "modules", "lib", "libs", "library",
    "assets", "content", "runtime", "jre", "node_modules", "tools",
    "output", "out", "target", "obj", "install", "installed", "app-64", "app-32",
}

CJK = re.compile(r"[\u4e00-\u9fff]")

# 打包应用（UWP）的目录名长这样：Microsoft.Windows.Search_cw5n1h2txyewy
# 尾巴那 13 位是包族标识（cw5n1h2txyewy / 8wekyb3d8bbwe 这类），不是名字的一部分。
# 2026-10-29 实测：这个兜底把「搜索」记成了「Microsoft.Windows.Search_cw」，
# 用户看到的是「我根本没打开过这个窗口」。所以这种名字整段丢弃，改用 exe 名。
PACKAGE_SUFFIX = re.compile(r"_[a-z0-9]{13}$", re.I)


def normalize_exe(name: str) -> str:
    """把 exe 文件名压成一个查表用的键。"""
    s = name.lower().strip()
    s = re.sub(r"\.exe$", "", s)
    s = re.sub(r"[\s\-_.]*unins\d*$", "", s)
    s = re.sub(
        r"[\s\-_.]*(setup|install|installer|launcher|launch|client|gui|console|helper|service|updater|update)\d*$",
        "", s,
    )
    s = re.sub(r"[\s\-_.]*(64|32|x64|x86)$", "", s)
    return re.sub(r"[\s\-_.]+", "", s)


def clean_dir(name: str) -> str:
    """把目录名洗成人话：去括号注释、去版本号、去尾巴。"""
    # 打包应用（UWP）的包族目录名 —— 尾巴那 13 位是包族标识，整段没有名字价值。
    # 返回空让调用方继续往上找，最终落到 exe 名（SearchApp → searchapp）。
    if PACKAGE_SUFFIX.search(name):
        return ""
    n = re.sub(r"\.(exe|com|msc|bat|cmd|lnk)$", "", name, flags=re.I)
    n = re.sub(r"[（(].*?[)）]", "", n)
    n = re.sub(r"[\s\-_]*[vV]?\d+(\.\d+)*.*$", "", n)
    return n.strip(" _-.")


class NameResolver:
    def __init__(self, names_dir: str):
        self.names_dir = names_dir
        self.dictionary = self._load("dictionary.json", {}).get("map", {})
        self.overrides = self._load("overrides.json", {})
        self.unknown_path = os.path.join(names_dir, "unknown.json")
        self.unknown = self._load("unknown.json", {})
        self._cache = {}

    def _load(self, filename: str, default):
        path = os.path.join(self.names_dir, filename)
        if not os.path.exists(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def save_unknown(self):
        if self.unknown:
            with open(self.unknown_path, "w", encoding="utf-8") as f:
                json.dump(self.unknown, f, ensure_ascii=False, indent=2, sort_keys=True)

    def _candidate_dirs(self, exe_path: str):
        """从 exe 往上找 4 层里第一个像人话的目录名。"""
        exe_key = normalize_exe(os.path.basename(exe_path))
        cur = os.path.dirname(exe_path)
        for _ in range(4):
            if not cur:
                break
            base = os.path.basename(cur)
            low = base.lower()
            if not base or low in GENERIC_DIRS:
                cur = os.path.dirname(cur)
                continue
            if normalize_exe(base) == exe_key:
                cur = os.path.dirname(cur)
                continue
            cleaned = clean_dir(base)
            if cleaned and len(clean_dir(cleaned)) >= 2:
                return cleaned
            cur = os.path.dirname(cur)
        return ""

    def resolve(self, exe_path: str, title: str = "") -> tuple:
        """返回 (显示名, 来源)。来源用于排查：override/词典/目录/文件名/未识别"""
        if exe_path in self._cache:
            return self._cache[exe_path]

        base = os.path.basename(exe_path)
        key = normalize_exe(base)

        # 1. 你改过的名字
        if key in self.overrides:
            got = (self.overrides[key], "override")
        # 2. 内置词库
        elif key in self.dictionary:
            got = (self.dictionary[key], "词典")
        # 3. 安装目录名
        elif self._candidate_dirs(exe_path):
            got = (self._candidate_dirs(exe_path), "目录")
        # 4. 文件名
        elif key:
            got = (clean_dir(base)[:24] or base, "文件名")
        else:
            got = (title[:24] or "未知", "未识别")

        # 记录认不出来的，方便以后补词库
        if got[1] in ("文件名", "未识别"):
            self.unknown[key] = {"exe": base, "path": exe_path, "title": title[:60]}

        self._cache[exe_path] = got
        return got


if __name__ == "__main__":
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from collector.winapi import visible_windows

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = NameResolver(os.path.join(root, "names"))

    print(f"{'窗口标题':<40} {'→ 表格里显示':<18} 来源")
    print("-" * 80)
    seen = set()
    for w in visible_windows():
        if w["exe"] in seen and not w["fg"]:
            continue
        seen.add(w["exe"])
        name, src = r.resolve(w["exe"], w["title"])
        print(f"{w['title'][:38]:<40} {name:<18} {src}")
