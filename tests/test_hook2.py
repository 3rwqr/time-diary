"""测试第二轮：解决「关闭时句柄已失效」的问题。

第一轮发现：DESTROY 事件到达时窗口已经死了，IsWindow()=false，取不到标题和 exe，
所以程序关掉了却不知道是谁关的。

标准解法：维护一张 hwnd → (exe, 标题) 的活表。
  SHOW 时登记，DESTROY/HIDE 时查表 —— 即使句柄失效也能说出是谁。

这一轮验证：
  1. 打开窗口有没有 SHOW
  2. 关闭窗口能不能靠查表识别出来
  3. 正常用电脑（不操作系统）时，误报有多少

用法：python tests/test_hook2.py [秒数]
"""

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time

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
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def _cls(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _exe(hwnd):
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


def usable(hwnd):
    """这个窗口是不是「用户在看的东西」。返回 True/False。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    root = user32.GetAncestor(hwnd, GA_ROOT)
    if root and root != hwnd:
        return False
    if not user32.IsWindowVisible(hwnd):
        return False
    if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return False
    if not _title(hwnd):
        return False
    return True


alive = {}      # hwnd -> {'exe','title','since'}
log = []
stats = {"raw": 0, "valid": 0, "reasons": {}}


def on_event(hook, event, hwnd, id_object, id_child, thread_id, ms):
    stats["raw"] += 1
    hwnd_val = int(hwnd or 0)
    name = EVENT_NAMES.get(event, f"0x{event:04X}")
    stamp = time.strftime("%H:%M:%S") + f".{int((time.time() % 1) * 1000):03d}"

    # ---- 前置过滤：只要窗口本身，不要内部控件 ----
    if id_object != OBJID_WINDOW or id_child != CHILDID_SELF:
        k = "非窗口本身"
        stats["reasons"][k] = stats["reasons"].get(k, 0) + 1
        return

    # ---- DESTROY / HIDE：句柄多半已经失效，靠活表回查 ----
    if event in (EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE):
        rec = alive.pop(hwnd_val, None)
        if rec is None:
            k = f"{name}-不在活表"
            stats["reasons"][k] = stats["reasons"].get(k, 0) + 1
            return
        # 隐藏但还活着（最小化）也算结束，和现在的口径一致
        stats["valid"] += 1
        line = f"  {stamp}  {name:<10} 关闭 {rec['exe']:<22} {rec['title'][:34]}"
        log.append(line)
        print(line)
        return

    # ---- SHOW / FOREGROUND：句柄有效，正常判定 ----
    if not usable(hwnd_val):
        k = f"{name}-不可用"
        stats["reasons"][k] = stats["reasons"].get(k, 0) + 1
        return

    exe = os.path.basename(_exe(hwnd_val))
    title = _title(hwnd_val)
    stats["valid"] += 1

    if event == EVENT_OBJECT_SHOW and hwnd_val not in alive:
        alive[hwnd_val] = {"exe": exe, "title": title, "since": stamp}
        line = f"  {stamp}  {name:<10} 打开 {exe:<22} {title[:34]}"
    else:
        alive[hwnd_val] = {"exe": exe, "title": title, "since": stamp}
        line = f"  {stamp}  {name:<10} 前台 {exe:<22} {title[:34]}"
    log.append(line)
    print(line)


def pump(seconds):
    end = time.time() + seconds
    msg = wt.MSG()
    while time.time() < end:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.01)


def main():
    total = int(sys.argv[1]) if len(sys.argv) > 1 else 45
    cb = WINEVENTPROC(on_event)
    hooks = []
    for ev in (EVENT_OBJECT_SHOW, EVENT_OBJECT_HIDE, EVENT_OBJECT_DESTROY,
               EVENT_SYSTEM_FOREGROUND):
        h = user32.SetWinEventHook(ev, ev, None, cb, 0, 0,
                                   WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
        hooks.append(h)

    print("钩子注册：", ["成功" if h else "失败" for h in hooks], "\n")
    print(f"监听 {total} 秒。第 8 秒开窗口 A，第 18 秒关 A；第 24 秒开 B，第 34 秒关 B\n")

    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_win.py")

    t0 = time.time()
    step = 0
    procs = []
    while True:
        el = time.time() - t0
        if el >= total:
            break
        if step == 0 and el >= 8:
            step = 1
            print(">>> 打开窗口 A（活 10 秒）")
            procs.append(subprocess.Popen([pyw, script, "钩子测试A", "10"]))
        if step == 1 and el >= 24:
            step = 2
            print(">>> 打开窗口 B（活 10 秒）")
            procs.append(subprocess.Popen([pyw, script, "钩子测试B", "10"]))
        pump(0.2)

    for h in hooks:
        user32.UnhookWinEvent(h)
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass

    print("\n========== 汇总 ==========")
    print(f"原始事件          : {stats['raw']}")
    print(f"有效（开/关/前台）: {stats['valid']}")
    for k, n in sorted(stats["reasons"].items(), key=lambda kv: -kv[1]):
        print(f"    {k:<18} {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
