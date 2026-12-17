"""窗口判定：这个窗口到底值不值得记进日记。

★ 为什么需要这一层（2026-10-29 实测得出）

  事件钩子只看「有窗口显示 / 拿到前台」。但 Windows 的壳层组件天天弹浮层：
  搜索框、开始菜单、输入法候选窗、锁屏、凭据对话框、文件选择器。
  它们都是真实窗口、都有标题、都会拿到前台焦点 —— 于是被老老实实记成了
  「Microsoft.Windows.Search_cw」「Microsoft.Windows.StartMenuExperienceHost_cw」。

  用户的原话是「我并没有打开过这些窗口」，说得非常准：这些不是「应用」，
  是系统在你敲键盘、按 Win 键时随手弹出来的零件，没有「用了多久」这个语义。

★ 根因是「两套标准」

  改动前：
    轮询路径 collector/recorder.py::collect_snapshot  → 跳过 C:\\Windows 下的进程
    事件路径 collector/window_hook.py::usable        → 完全没有这个检查
  所以同一个程序在两条路上结论不同，壳层窗口全部从事件那条路漏了进来，
  而且「翻文件」这种你主动开的程序反而只在事件路径里出现过。

  现在两条路都走 why_skip()，判定只有一处，改一处两边都生效。

★ 判据为什么是「目录」而不是「名单」

  C:\\Windows\\SystemApps\\ 下实测 34 个 exe：搜索、开始菜单、Shell 体验宿主、
  输入法、锁屏、文件选择器、凭据对话框、讲述人…… 没有一个是你主动打开的。
  按目录判，一次覆盖全部，将来系统更新加了新组件也自动挡住，不用逐个补名单。

★ 反过来的风险：C:\\Windows 下确实有几个你会主动开的

  explorer（文件资源管理器）、notepad、cmd、regedit、任务管理器……
  所以不是「整个 C:\\Windows 一律不记」，而是「除了白名单都不记」。
  白名单漏了谁，你说一声我就加 —— 宁可漏记一个系统工具，也不要把壳层噪音放进来。
"""

import os
import re

SYSTEM_ROOT = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows"))
SYSTEM_APPS_PREFIX = os.path.normcase(os.path.join(SYSTEM_ROOT, "systemapps")) + os.sep

# SystemApps 之外偶尔也会出现的壳层进程（System32 / 根目录）
SHELL_APPS = {
    # UWP 宿主：顶着它的是「设置」「照片」「计算器」这类应用。
    # 记下来名字全是 ApplicationFrameHost，看不出你干了啥，所以整体跳过。
    "applicationframehost.exe",
    "sihost.exe",                  # Shell Infrastructure Host
    "dwm.exe",                     # 桌面窗口管理器
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchapp.exe",
    "searchhost.exe",
    "textinputhost.exe",           # 输入法候选窗
    "lockapp.exe",
    "securityhealthsystray.exe",
}

# C:\Windows 下「你确实会主动打开」的少数几个，其余一律当系统零件
USER_APPS = {
    "explorer.exe",                # 文件资源管理器
    "notepad.exe",
    "mspaint.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "regedit.exe",
    "taskmgr.exe",
    "calc.exe",
    "mstsc.exe",
    "snippingtool.exe",
    "magnify.exe",
    "osk.exe",                     # 屏幕键盘
    "charmap.exe",
    "control.exe",
    "write.exe",
    "dxdiag.exe",
    "compmgmt.msc",
}

# 包族名：Microsoft.Windows.Search_cw5n1h2txyewy 这种，出现在标题里就说明是壳层
PACKAGE_TITLE = re.compile(r"^[A-Za-z][\w.]*_[a-z0-9]{13}$", re.I)


def exe_name(exe_path: str) -> str:
    return os.path.basename(exe_path or "").lower()


def why_skip(exe: str, title: str, cfg: dict = None) -> str:
    """要记就返回空串；不该记就返回一句人话原因（写进日志，方便排查）。

    cfg 里用到的两个键：
      exclude_exe             你在设置里加的进程黑名单（文件名，不分大小写）
      exclude_title_keywords  标题里出现这些词就不记
    """
    cfg = cfg or {}

    if not exe:
        return "取不到进程"

    low = os.path.normcase(exe)
    base = exe_name(exe)

    # 1) 系统壳层：搜索、开始菜单、输入法、锁屏、文件选择器…
    if low.startswith(SYSTEM_APPS_PREFIX):
        return "系统壳层（SystemApps）"

    # 2) 系统目录下的其它进程：只放行白名单
    if low.startswith(SYSTEM_ROOT + os.sep):
        if base in SHELL_APPS:
            return "系统壳层进程"
        if base not in USER_APPS:
            return "系统目录且不是你会主动打开的程序"

    # 3) 标题本身是包族名（某些壳层窗口会把包名当标题）
    if title and PACKAGE_TITLE.match(title):
        return "壳层窗口（标题是包名）"

    if not (title or "").strip():
        return "没有标题"

    # 4) 你在设置里配的规则，优先级最低 —— 前面几条是硬道理，不该被你覆盖
    if base in {str(e).lower().strip() for e in cfg.get("exclude_exe", [])}:
        return "你在设置里排除了这个程序"

    for kw in cfg.get("exclude_title_keywords", []):
        if kw and kw in title:
            return "标题里有你在设置里排除的词：" + kw

    return ""
