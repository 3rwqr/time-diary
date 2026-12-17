"""窗口事件订阅：只在窗口打开 / 关闭 / 切前台时才被唤醒，平时一次都不查。

★ 为什么能用（这是 2026-10-28 第二轮实测的结论，第一轮是被我筛错了）

  Windows 的 SetWinEventHook 会给「每个窗口（含程序内部每个小控件）」都发事件，
  所以裸用会收到满屏噪音（第一轮 8 秒 68 条，66 条是 Chrome 内部控件在抖）。

  但只要加上三层过滤，噪音就掉到 2%：
    1. idObject == OBJID_WINDOW(0) 且 idChild == 0   → 只要窗口本身，不要控件
    2. GetAncestor(GA_ROOT) == hwnd                  → 只要顶层窗口，不要子窗口
    3. 可见 + 非 toolwindow + 有标题                  → 和 winapi.py 同一套标准

  实测（45 秒，期间开关两个窗口）：
      原始事件 153 条 → 通过过滤 8 条，全部是真实的开/关/切前台
      单次回调最长 0.9 毫秒
      开关时间戳精确到毫秒（23:17:56.082 打开、23:18:06.102 关闭）

★ 关键陷阱：DESTROY 事件到达时窗口已经死了

  IsWindow(hwnd) 返回 false，取不到标题也取不到进程 —— 也就是「关掉了但不知道
  是谁关的」。第一轮测试就是栽在这里（20 条 DESTROY 全被当成无效丢弃）。

  解法：维护一张 hwnd → (exe, 标题) 的活表。SHOW 时登记，HIDE/DESTROY 时查表。
  第二轮实测证明这样能准确说出「pythonw.exe 的『钩子测试A』在 23:18:06 关了」。

★ 已知限制（必须靠对账兜底，不能只靠事件）

  UIPI：普通权限的进程收不到「管理员权限程序」的窗口事件。你要是用管理员身份
  跑某个程序，它开了关了这边可能一点动静都没有。EnumWindows 不受这个限制，
  所以兜底对账（默认 5 分钟一次）是必须的保险丝，不能省。
"""

import ctypes
import ctypes.wintypes as wt
import os
import time

try:
    from collector.window_filter import why_skip
    from collector.winapi import window_title      # 只有一份实现，见 winapi.window_title
except ImportError:                      # 直接从 collector/ 目录里跑的时候
    from window_filter import why_skip
    from winapi import window_title

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
EVENT_SYSTEM_FOREGROUND = 0x0003

EVENT_NAMES = {
    EVENT_OBJECT_DESTROY: "DESTROY",
    EVENT_OBJECT_SHOW: "SHOW",
    EVENT_OBJECT_HIDE: "HIDE",
    EVENT_SYSTEM_FOREGROUND: "FOREGROUND",
}

OBJID_WINDOW = 0
CHILDID_SELF = 0
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PM_REMOVE = 0x0001
QS_ALLINPUT = 0x04FF
MWMO_INPUTAVAILABLE = 0x0004

WINEVENTPROC = ctypes.WINFUNCTYPE(
    None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD
)

user32.SetWinEventHook.argtypes = [
    wt.DWORD, wt.DWORD, wt.HMODULE, WINEVENTPROC, wt.DWORD, wt.DWORD, wt.DWORD
]
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = [wt.HANDLE]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.MsgWaitForMultipleObjectsEx.argtypes = [
    wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.DWORD
]
user32.MsgWaitForMultipleObjectsEx.restype = wt.DWORD

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def window_exe(hwnd) -> str:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def usable(hwnd) -> bool:
    """这个窗口是不是「用户在看的东西」—— 判定标准和 winapi.py 完全一致。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    root = user32.GetAncestor(hwnd, GA_ROOT)
    if root and root != hwnd:
        return False
    if not user32.IsWindowVisible(hwnd):
        return False
    if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return False
    if not window_title(hwnd):
        return False
    return True


class WindowWatcher:
    """订阅窗口事件。install() 之后靠 pump() 泵消息，事件会进 self.queue。

    对外只暴露三件事：
      queue    待处理事件，元素是 ("open"/"close"/"focus", exe路径, 标题)
      pump()   泵一段时间消息（事件在此期间到达并被记录）
      stats()  自测用：原始多少条、有效多少条

    cfg 会传给 window_filter.why_skip()，让过滤标准和轮询路径完全一致。
    """

    def __init__(self, cfg: dict = None):
        self.cfg = cfg or {}
        self.queue = []
        self._alive = {}          # hwnd -> {"exe":..., "title":...}
        self._hooks = []
        self._cb = WINEVENTPROC(self._on_event)
        self._last_fg = 0         # 上一次报过前台的 hwnd，相同就不重复报
        self._last_fg_title = ""
        self.installed = False
        self.raw = 0
        self.valid = 0
        self.dropped = 0
        self.skipped = 0          # dropped 里有多少是「判出来不是应用」的
        self.last_skip = None     # (原因, exe, 标题)，排查时打出来看
        self.max_cost_ms = 0.0

    # ---- 回调：必须极快，主循环还在等着 ----
    def _on_event(self, hook, event, hwnd, id_object, id_child, _tid, _ms):
        t0 = time.perf_counter()
        self.raw += 1
        h = int(hwnd or 0)
        name = EVENT_NAMES.get(event, "")

        try:
            # 过滤层 1：只要窗口本身，不要程序内部控件
            if id_object != OBJID_WINDOW or id_child != CHILDID_SELF:
                self.dropped += 1
                return

            # 关闭 / 隐藏：句柄多半已经失效，靠活表回查是谁
            if event in (EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE):
                rec = self._alive.pop(h, None)
                if rec is None:
                    self.dropped += 1
                    return
                self.valid += 1
                self.queue.append(("close", rec["exe"], rec["title"]))
                return

            # 打开 / 切前台：句柄还有效，可以做完整判定
            if not usable(h):
                self.dropped += 1
                return
            exe = window_exe(h)
            if not exe:
                self.dropped += 1
                return
            title = window_title(h)

            # ★ 和轮询路径同一套判定：系统壳层（搜索、开始菜单、输入法、锁屏）
            #   不是「应用」，不该占一条日记。判定逻辑全在 window_filter.py。
            reason = why_skip(exe, title, self.cfg)
            if reason:
                self.skipped += 1
                self.last_skip = (reason, os.path.basename(exe), title[:40])
                self.dropped += 1
                return

            is_new = event == EVENT_OBJECT_SHOW and h not in self._alive
            self._alive[h] = {"exe": exe, "title": title}

            if event == EVENT_SYSTEM_FOREGROUND:
                # 同一个窗口反复切前台，只在标题变了时才报一次
                if h == self._last_fg and title == self._last_fg_title:
                    self.dropped += 1
                    return
                self._last_fg, self._last_fg_title = h, title

            self.valid += 1
            self.queue.append(("open" if is_new else "focus", exe, title))
        finally:
            cost = (time.perf_counter() - t0) * 1000
            if cost > self.max_cost_ms:
                self.max_cost_ms = cost

    # ---- 安装 / 卸载 ----
    def install(self) -> bool:
        for ev in (EVENT_OBJECT_SHOW, EVENT_OBJECT_HIDE, EVENT_OBJECT_DESTROY,
                   EVENT_SYSTEM_FOREGROUND):
            h = user32.SetWinEventHook(
                ev, ev, None, self._cb, 0, 0,
                WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
            )
            if not h:
                self.uninstall()
                return False
            self._hooks.append(h)
        self.installed = True
        return True

    def uninstall(self) -> None:
        for h in self._hooks:
            try:
                user32.UnhookWinEvent(h)
            except Exception:
                pass
        self._hooks.clear()
        self.installed = False

    # ---- 泵消息 ----
    def pump(self, seconds: float) -> None:
        """最多待 seconds 秒；一有事件就立刻返回，让主循环马上处理。

        这样从「窗口出现」到「记下来」的延迟是毫秒级，而不是等满一个周期。

        实现上用 MsgWaitForMultipleObjectsEx 阻塞等待，不是 sleep 轮询 ——
        没有事情发生的时候线程是真的在睡，不占 CPU、也不反复唤醒。

        注意：WINEVENT_OUTOFCONTEXT 的事件是靠消息队列投递的，
        所以不发消息、不泵队列的话，回调永远不会被调用。
        """
        end = time.time() + seconds
        msg = wt.MSG()
        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if self.queue:
                return
            left = end - time.time()
            if left <= 0:
                return
            # 有消息到达、或者超时，才醒
            user32.MsgWaitForMultipleObjectsEx(
                0, None, int(min(left, 0.5) * 1000), QS_ALLINPUT, MWMO_INPUTAVAILABLE
            )

    def take(self):
        """取走并清空事件队列。"""
        if not self.queue:
            return []
        items, self.queue = self.queue, []
        return items

    def snapshot_alive(self) -> dict:
        """当前活表里的 hwnd → exe，对账时用来交叉验证。"""
        return {h: v["exe"] for h, v in self._alive.items()}

    def seed(self, hwnd, exe, title) -> None:
        """启动时把已经开着的窗口登记进活表（钩子不会补发已存在窗口的 SHOW）。"""
        self._alive[int(hwnd or 0)] = {"exe": exe, "title": title}

    def reset_alive(self) -> None:
        """清空活表。对账时用：拿真实窗口清单重新种一遍，让账和现实对齐。"""
        self._alive.clear()
        self._last_fg = 0
        self._last_fg_title = ""
