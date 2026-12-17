"""窗口枚举：只返回「有可见顶层窗口」的进程。

设计要点：
用「有没有可见窗口」来天然排除后台进程（更新器、驱动、输入法引擎）。
所以不需要维护一个巨大的黑名单 —— 没有窗口的程序自动就进不来。
"""

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.GetForegroundWindow.restype = wintypes.HWND

class LASTINPUTINFO(ctypes.Structure):
    """Windows 自己维护的「最后一次键盘或鼠标动作」记录。

    结构就两个字段：cbSize 必须先填成结构体大小，否则调用直接失败；
    dwTime 是那一刻的 tick 计数（开机以来的毫秒数，32 位，约 49.7 天回绕一次）。
    """
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


MONITOR_DEFAULTTONEAREST = 2
MONITORINFOF_PRIMARY = 1

user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
kernel32.GetTickCount.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _exe_path(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def window_title(hwnd) -> str:
    """窗口标题，取不到就是空字符串。

    公开的（不带下划线）：window_hook 里要用同一份实现。
    以前这里叫 _window_title、window_hook 里又抄了一遍一模一样的 6 行，
    改一处忘一处时两边行为会悄悄分叉。
    """
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def visible_windows():
    """返回 [{'hwnd','exe','title','pid','fg'}]

    hwnd 是给 window_hook 用的：启动时要把已经开着的窗口登记进它的活表，
    这样之后收到 HIDE/DESTROY 才知道关的是谁。
    """
    raw = []

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        # 跳过工具窗口（悬浮提示、隐形辅助窗），它们不是「你在用」的东西
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        title = window_title(hwnd)
        if not title:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        raw.append((hwnd, pid.value, title))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)

    fg = user32.GetForegroundWindow()
    path_cache = {}
    result = []
    for hwnd, pid, title in raw:
        if pid not in path_cache:
            path_cache[pid] = _exe_path(pid)
        exe = path_cache[pid]
        if not exe:
            continue
        result.append({
            "hwnd": hwnd,
            "exe": exe,
            "title": title,
            "pid": pid,
            "fg": hwnd == fg,
        })
    return result


def foreground_window():
    """当前前台窗口：(hwnd, exe, title)。没有前台窗口时返回 (0, "", "")。

    只查一个窗口，不枚举 —— 毫秒级，可以放进 0.5 秒的心跳里。
    """
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, "", ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, _exe_path(pid.value), window_title(hwnd)


def foreground_hwnd():
    """只要句柄，不查它是哪个程序 —— 判全屏用，微秒级。"""
    return user32.GetForegroundWindow()


def idle_seconds() -> float:
    """距离最后一次键盘/鼠标动作过了多少秒。0 = 刚动过。

    ★ 这是 Windows 自己在记，不是我们去挂钩子 —— 不监听按键内容，
      只问「上次动作是多久以前」，隐私上干净得多。ActivityWatch 的
      aw-watcher-afk 在 Windows 上用的就是这一个接口。

    ★ 一个必须知道的局限：**它只认键盘和鼠标，不认手柄**。
      用手柄玩游戏时，人一直醒着，这个数却会一路涨到阈值 ——
      所以判离开之前还会再看一眼「当前是不是全屏」（见 is_fullscreen）。
    """
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now = kernel32.GetTickCount()
    # 两个 tick 都是 32 位、同一起点，相减再和 0xFFFFFFFF 取与，
    # 就能扛住 49.7 天一次的回绕（直接减会得到负数或巨大数）。
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0


def is_fullscreen(hwnd) -> bool:
    """这个窗口是不是占满了整块屏幕。

    判据：窗口矩形盖住了它所在显示器的**完整**矩形（rcMonitor，不是工作区）。
    用工作区判断会把「最大化」也算成全屏 —— 最大化会避开任务栏，尺寸少几十像素，
    所以拿 rcMonitor 比才分得清「最大化」和「全屏」。

    用途：全屏的时候（游戏、全屏放视频）手不动是常态，不能因为没输入就判人走了。
    """
    if not hwnd:
        return False
    rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not mon:
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return (rect.left <= m.left and rect.top <= m.top
            and rect.right >= m.right and rect.bottom >= m.bottom)


if __name__ == "__main__":
    wins = visible_windows()
    print(f"当前有 {len(wins)} 个可见窗口\n")
    for w in wins:
        mark = "*" if w["fg"] else " "
        print(f"{mark} {w['title'][:44]:<46} {w['exe'][-46:]}")
