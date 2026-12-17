"""托盘常驻：后台默默记录，不占桌面、不用一直开着黑窗口。

这就是「像壁纸一样放着」的那个进程。双击 启动.bat 之后：
  1. 它自己在右下角托盘里挂一个图标
  2. 它拉起两个子进程：采集器（记录）、界面服务（看数据）
  3. 窗口关不关都不影响记录，只有右键 → 退出 才真的停

为什么用纯 ctypes 而不是 pystray：
  不装任何第三方库，Python 装好就能跑，将来打包成 exe 也小。

右键菜单：打开界面 / 打开数据文件夹 / 打开日志 / 开机自启（可勾） / 退出
左键单击或双击：打开界面
"""

import base64
import ctypes
import ctypes.wintypes as wt
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from bootstrap import ensure_config, read_version  # noqa: E402
import ui.dayclock as dayclock  # noqa: E402

CONFIG_PATH = os.path.join(ROOT, "config", "config.json")
ICON_PATH = os.path.join(ROOT, "assets", "icon.ico")
LOG_DIR = os.path.join(ROOT, "logs")
STOP_FILE = os.path.join(LOG_DIR, ".stop")
TRAY_LOG = os.path.join(LOG_DIR, "tray.log")

# 补全提醒今天已经"端到眼前"过没有（一行一个 `<日期>/due` 或 `<日期>/missed`）。
# 为什么要记：提醒是画在页面右下角的，页面没开就什么都不发生。托盘负责
# 在到点时把界面打开（见 Runtime.fill_guard），但一天只许打开一次 ——
# 不然每分钟都来提窗口，他手动切走又被拽回来，比不提醒还烦。
FILL_MARK = os.path.join(LOG_DIR, ".fill-opened")

# 晚上那条「有英文要改一下」的通知今天弹过没有（一行一个 `<日期>/english`）。
# 和补全提醒同一条思路：一天只弹一次，不然每分钟一条把人烦死。
ENGLISH_MARK = os.path.join(LOG_DIR, ".english-reminded")

# 界面点「保存并重启」时的握手信号（纯文件，不搞端口 / 管道，挂了也能看出来）：
#   .restart   界面写，内容 {"id": ...}，意思是"请重载采集器"
#   .restarted 托盘写完回执，内容 {"id": ...}，界面凭 id 认出是自己那一次
RESTART_FILE = os.path.join(LOG_DIR, ".restart")
RESTARTED_FILE = os.path.join(LOG_DIR, ".restarted")

# 采集器单实例锁的名字（⚠ 必须和 collector/recorder.py 里的 MUTEX_NAME 一字不差）。
# 托盘开跑前先"问"一下这把锁在不在：在，说明已经有一个采集器在记（多半是手工起的），
# 那就不重复起第二个 —— 两个一起写，同一天的数据会重复、时长翻倍。
RECORDER_MUTEX = r"Local\TimeDiary.Recorder"

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ── 常量 ──────────────────────────────────────────────
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_COMMAND = 0x0111
WM_TIMER = 0x0113
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
# NIF_INFO：让托盘图标弹一条系统通知（Windows 10 起会被系统画成右下角的横幅，
# 而不是当年那种灰扑扑的小气球）。2026-11-05 加，见 Runtime._remind_once。
NIF_INFO = 0x10
NIIF_NONE, NIIF_INFO, NIIF_WARNING, NIIF_ERROR = 0x00, 0x01, 0x02, 0x03
# 点击通知时，系统往我们的窗口回一条「回调消息 + 5」——
# 回调消息是 WM_TRAY，所以这条的 lParam 低字是 0x0405。
NIN_BALLOONUSERCLICK = 0x0405
IMAGE_ICON = 1
LR_LOADFROMFILE, LR_DEFAULTSIZE = 0x10, 0x40
MF_STRING, MF_SEPARATOR, MF_CHECKED = 0x00, 0x800, 0x08
TPM_RIGHTBUTTON, TPM_LEFTALIGN, TPM_BOTTOMALIGN = 0x02, 0x00, 0x20
SW_RESTORE = 9
ERROR_ALREADY_EXISTS = 183

ID_OPEN, ID_FOLDER, ID_LOG, ID_AUTOSTART, ID_RELOAD, ID_EXIT = 101, 102, 103, 104, 106, 105
ID_TEST_NOTIFY = 107     # 托盘菜单「补全空余时间」：不用等到点也能验
TIMER_HEALTH = 1          # 定时器编号
TIMER_POPUP = 2           # 自绘提示卡片「自己消失」的定时器
WM_SHOW_POPUP = WM_APP + 2
POPUP_CLASS = "TimeDiaryPopupWnd"
POPUP_MS = 9000           # 卡片显示多久（毫秒）自己收
POPUP_MAX_S = 12          # 硬上限（秒）：定时器万一没到，健康检查兜底销毁
SPI_GETWORKAREA = 0x0030  # 「可用桌面」= 屏幕减掉任务栏，卡片照它摆

# ── 补全小窗（2026-11-06，用户第三十八轮） ─────────────────────
# 用户原话：「点开始补全后直接把图片这个放在桌面右下角，而不是先打开这个
# 界面，出现这个界面的右下角」。做法：用 Edge 应用模式开一个 430×430 的无地址栏
# 小窗，指向 /?fill=<日期>&mini=1，再由 Win32 把它钉到可用桌面的右下角。
CARD_TITLE = "补一下"          # 小窗的窗口标题（页面里 document.title 也设成这个）
# 卡片本身的大小 = 页面视口大小（**不是**窗口大小）。窗口要比它大一圈 ——
# Chromium 应用模式的窗口自己画一条 30 像素高的标题栏，那一圈开出来之后被裁掉。
CARD_W, CARD_H = 430, 400
CARD_GAP = 12                  # 离屏幕边的留白
# ★ 卡片可以**比 CARD_H 矮**（2026-11-07 凌晨，用户：「下面不要留这么一大片空白」）。
#   430×400 是"要填空档"那张卡的尺寸 —— 它得装下一个时间段、两行输入、几颗按钮。
#   但收尾那两种卡（"这一天没有空档要补了" / "空档都过了一遍"）只有三四行字，
#   实测内容只有 127 像素高，剩下的 270 像素全是照片背景，看着像卡坏了。
#   所以页面会报一个"其实只要这么高"，这里照着收矮；这个数是收矮的下限，
#   再矮就贴成一条，反而认不出是张卡片。
CARD_MIN_H = 120
# ★ 收尾卡开窗就该这么高（2026-11-07 凌晨，用户：「还是会闪一下，你要从根源上修」）。
#   上一版是"先按 400 开出来、等页面量完再收矮"—— 收是收对了，可他先看见的
#   那张 400 高的窗、再看着它缩上去，就是一次闪。这个数让窗口**第一帧就是对的**：
#   "这一天没有空档要补了" 实测内容 127，开 128（留 1 像素余量，
#   差 8 像素以内不再动它，见 `_sync_card`）。
CARD_SHORT_H = 128
# ★ 小窗专用的一份浏览器数据目录（2026-11-06 晚加）。
#   为什么必须独立：Edge 已经在跑的时候，命令行给的 `--window-size` /
#   `--window-position` 会被**整个忽略**（实测新窗永远 945×1060、贴在 (10,10)），
#   于是"点一下通知，屏幕左边先闪一个大窗口"。带一份独立的 user-data-dir，
#   Chromium 会另起一个进程、老老实实照参数开窗 —— 实测窗口一出现就在右下角
#   430×400，屏幕上根本看不到左上角那一下。
#   代价：冷启动 1.06 秒（复用已有进程是 0.5 秒）。慢半秒换掉一次闪烁，值。
# ★ 2026-11-24 搬回自己家。原来放在 %LOCALAPPDATA%\时间日记\card_profile ——
#   名字还正好叫「时间日记」，在 AppData 里一眼就看见，用户明确要求：
#   「有关时间日记的所有文件夹都要在自己本身文件夹里，不要在别的地方出现」。
#   现在收进项目自己的 logs/ 里（logs/ 不进 git，也不会被打包发出去）。
CARD_PROFILE = os.path.join(ROOT, "logs", "card_profile")
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010        # 摆位置的时候别把他正在打的字抢走焦点
SWP_FRAMECHANGED = 0x0020      # 改了窗口样式之后必须带上，不然非客户区不重算
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4          # 露脸但不抢焦点

# ── 去掉小窗的标题栏和边框（2026-11-06 深夜，用户：「外面那个框多余」）──
# 一张卡片上写着「补一下」、右边还有 − □ × 三颗按钮，而卡片自己右上角本来就
# 有一颗 ×。那圈框只是 Edge 给的窗框，跟这张卡没有关系。
GWL_STYLE = -16
WS_CAPTION = 0x00C00000        # = WS_BORDER | WS_DLGFRAME
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_POPUP = 0x80000000
FRAME_BITS = (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU
              | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
# Chromium 应用模式**自己画**的那条标题栏有多高（100% 缩放实测 30）。
# 只用来在页面还没报出视口尺寸之前先估着裁一刀；真值由页面反推。
CAPTION_EST = 30

# 2 秒一次。原来 30 秒：界面点了「保存并重启」要等最多半分钟才有反应，
# 而且顺带用来"盯着配置改名"。空转代价是两次 poll() + 一次 stat，微秒级。
HEALTH_INTERVAL_MS = 2000

# 小窗取件间隔（秒）。页面点了「开始补全」要等这个时间才看见窗 ——
# 1.5 秒是"几乎感觉不到"和"别空转太凶"之间的折中，一次请求几十字节。
CARD_POLL_SEC = 1.5

# ★ 自动开出来的小窗，没人理就自己收掉（2026-11-06 晚第四十一轮）。
#   以前这张卡只有"他点了通知"才出现，收不收是他自己的事；现在到点自己冒出来，
#   就得自己走 —— 不然一张置顶的窗会在他屏幕角上过夜，第二天早上还压在那儿。
#   判据是"多久没被点到"：他一直在填（窗口在前台）就一直算"有人理"，
#   0.5 秒看一次 —— 这一圈不只数"没人理"，还顺手看一眼"内容是不是变短了"
#   （补完最后一段那张收尾卡要收矮，只活 3 秒，5 秒一次就来不及了）。
#   一次 EnumWindows + 一次读标题，微秒级。
CARD_WATCH_SEC = 0.5
CARD_IDLE_MAX_S = 1800        # 连续 30 分钟没人碰 = 他不需要这张卡了
# ★ 收尾卡（"补了 1 段" / "这一天没有空档要补了"）最多在屏幕上待多久（2026-11-08）。
#   页面自己 3~4.5 秒就收，这里只是兜底：窗口被压在游戏后面时浏览器会掐定时器，
#   页面收不动 —— 那张"正在重写日记…"就会一直挂着。托盘这条线程不受那套管。
CARD_DONE_MAX_S = 5.0
# 小窗从"按下启动"到"真的露脸"这一段（实测 1 秒左右）。这段时间里屏幕上
# 还看不见它，但也不能再开第二张 —— 判"有没有卡开着"时要算上。
CARD_STARTUP_S = 15
# 等页面把视口尺寸报上来最多等多久（400 × 20 毫秒 = 8 秒）。
# 热启动半秒就报到，冷启动（新 profile 第一次）要一两秒；等不到就按估算裁
# （差几像素，不影响用）。这条线程是后台的，多等几秒不挡任何事。
CARD_VIEWPORT_TRIES = 400

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
    ]


class PAINTSTRUCT(ctypes.Structure):
    """BeginPaint 要的那块。ctypes.wintypes 里没有，只能自己写。"""
    _fields_ = [
        ("hdc", wt.HDC),
        ("fErase", wt.BOOL),
        ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL),
        ("fIncUpdate", wt.BOOL),
        ("rgbReserved", wt.BYTE * 32),
    ]


# ── 函数签名（不声明的话 64 位下句柄会被截断）──────────
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wt.HWND
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.DestroyWindow.argtypes = [wt.HWND]
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.AttachThreadInput.restype = wt.BOOL
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                              ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
user32.SystemParametersInfoW.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wt.HICON
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
# 摆窗口位置（2026-11-06）。★ 命令行 --window-position 在同名旧窗口存在时
# 会被 Chromium 忽略（crbug 178104），所以位置最终还是得自己 SetWindowPos。
user32.SetWindowPos.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
# 改窗口样式（去掉小窗的标题栏和边框）。★ 样式必须是**有符号 32 位**：
# WS_POPUP 最高位是 1，当无符号传进 c_long 会溢出，所以进出都过一手 _i32。
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, wt.LONG]
user32.SetWindowLongW.restype = wt.LONG
# 裁剪窗口（只留卡片那一块，把 Chromium 自画的标题栏切掉）
user32.GetWindowRgn.argtypes = [wt.HWND, wt.HRGN]
user32.GetWindowRgn.restype = ctypes.c_int
user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int
# 估标题栏高度要按 DPI 缩放（Win10 1607+ 才有，没有就按 96 算）
try:
    user32.GetDpiForWindow.argtypes = [wt.HWND]
    user32.GetDpiForWindow.restype = wt.UINT
except AttributeError:
    pass
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
# 「现在能不能弹通知」：5 才是"可以"，2/3 是全屏程序/游戏在占着屏幕。
QUNS_BUSY = 2                     # 全屏程序在跑，或开了"演示设置"
QUNS_RUNNING_D3D_FULL_SCREEN = 3  # 独占全屏的 D3D 游戏
QUNS_ACCEPTS_NOTIFICATIONS = 5
shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
shell32.SHQueryUserNotificationState.restype = ctypes.c_long

# ── 自绘提示卡片要用的 GDI ──
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
gdi32.CreateSolidBrush.argtypes = [wt.DWORD]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.DWORD, wt.DWORD, wt.DWORD, wt.BYTE, wt.BYTE, wt.BYTE, wt.BYTE, wt.BYTE,
    wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
gdi32.CreateRoundRectRgn.restype = wt.HRGN
gdi32.SetTextColor.argtypes = [wt.HDC, wt.DWORD]
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
# 裁剪窗口用（把小窗裁成"就是那张卡片"）
gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
gdi32.CreateRectRgn.restype = wt.HRGN
gdi32.GetRgnBox.argtypes = [wt.HRGN, ctypes.POINTER(wt.RECT)]
gdi32.GetRgnBox.restype = ctypes.c_int
gdi32.SelectObject.argtypes = [wt.HDC, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wt.HDC
user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int,
                             ctypes.POINTER(wt.RECT), wt.UINT]
user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HINSTANCE
kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.OpenMutexW.restype = wt.HANDLE
SYNCHRONIZE = 0x00100000


def recorder_running_elsewhere() -> bool:
    """现在是不是已经有一个采集器拿着锁了。

    只 Open 不 Create：不会因为我们这一问而凭空造出锁对象，
    也就不会把刚好同时启动的那个采集器挤掉（它会以为已经有人在跑）。
    """
    h = kernel32.OpenMutexW(SYNCHRONIZE, False, RECORDER_MUTEX)
    if not h:
        return False
    kernel32.CloseHandle(h)
    return True


def log(msg: str) -> None:
    """托盘自己也要能留下痕迹 —— 因为它是无窗口的，出问题没地方看。"""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(TRAY_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    try:
        if sys.stdout is not None:
            print(line, flush=True)
    except Exception:
        pass


def load_config() -> dict:
    ensure_config()                     # 第一次运行：从 config.example.json 复制一份
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return {k: v for k, v in cfg.items() if not k.startswith("_")}


def port_open(port: int, timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_port(port: int, seconds: float = 10.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.2)
    return False


def port_owner(port: int, timeout: float = 1.5) -> str:
    """这个端口上是谁在听。

    返回 ""（没人）、"ours"（本程序的界面服务）、"other"（别的程序）。

    为什么要分清（2026-11-06 补）：只判断「端口能连上」的话，端口被别的程序
    占着时会被当成「已经有一个实例在跑了」，于是把浏览器指向别人的网页 ——
    看起来像程序坏了，其实只是端口撞了。判据是自家接口 /api/version 回一个
    带 v 的 JSON，别人不会这么回。
    """
    if not port_open(port):
        return ""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.request("GET", "/api/version")
            resp = conn.getresponse()
            body = resp.read(4096)
        finally:
            conn.close()
        obj = json.loads(body.decode("utf-8", "replace"))
        if isinstance(obj, dict) and "v" in obj:
            return "ours"
    except Exception:                # noqa: BLE001 —— 连不上/不是 JSON，都算别人
        pass
    return "other"


def find_edge():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.isfile(p):
            return p
    return None


def find_ui_window(title_part: str, visible_only: bool = True):
    """找界面的那个 Edge 窗口（默认要求可见 + 是 Chromium 窗口类）。

    ★ 不能用 FindWindowW(None, 标题)：它不看窗口是否可见，而我们自己的托盘
      宿主窗口标题也叫「时间日记」—— 会先匹配到那个隐藏窗口，于是点菜单
      什么都不会发生。
    ★ `visible_only=False` 是给小窗那一路用的（2026-11-06 晚第四十一轮）：
      自动开的卡现在是"先隐身长出来、摆好位置再露脸"，露脸之前它不可见，
      用默认参数找就是"永远找不到"。
    """
    found = []

    def cb(hwnd, _):
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if title_part not in buf.value:
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if "Chrome_WidgetWin" in cls.value:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else None


def run_hidden(args) -> None:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.run(args, creationflags=flags, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── 开机自启：在「启动」文件夹里放一个快捷方式 ──────────
def autostart_lnk() -> str:
    base = os.environ.get("APPDATA", "")
    return os.path.join(base, r"Microsoft\Windows\Start Menu\Programs\Startup",
                        "时间日记.lnk")


def autostart_enabled() -> bool:
    return os.path.isfile(autostart_lnk())


def set_autostart(enable: bool) -> bool:
    """用 PowerShell 建/删快捷方式。用 -EncodedCommand 传参，中文路径不会乱码。"""
    lnk = autostart_lnk()
    if not enable:
        try:
            if os.path.exists(lnk):
                os.remove(lnk)
            return True
        except OSError as e:
            log(f"删除开机自启失败: {e}")
            return False

    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    script = (
        f'$s = (New-Object -ComObject WScript.Shell).CreateShortcut("{lnk}");'
        f'$s.TargetPath = "{pyw}";'
        f'$s.Arguments = \'"{os.path.join(ROOT, "tray.py")}"\';'
        f'$s.WorkingDirectory = "{ROOT}";'
        f'$s.WindowStyle = 7;'
        f'$s.IconLocation = "{ICON_PATH}";'
        f'$s.Description = "时间日记";'
        f'$s.Save()'
    )
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc])
    ok = os.path.isfile(lnk)
    log(f"开启开机自启: {'成功' if ok else '失败'}")
    return ok


# ── 子进程管理 ────────────────────────────────────────
def can_notify(state=None) -> bool:
    """现在这个时刻，系统允不允许弹通知。

    ★ 为什么要有这一步（2026-11-05 深夜实测出来的）：
      用户当时正在全屏玩《肉鸽游戏》。那一刻：
        · `Shell_NotifyIcon(NIF_INFO)` 返回 True，屏幕上什么都没有；
        · 自己画一个 topmost 窗口，`IsWindowVisible` 也是 True，还是什么都看不到
          （Unity 独占全屏，普通窗口根本轮不到合成）。
      两次截屏都只有纯游戏画面 —— 说明不是"弹了没显示"，而是**这时候不该弹**。
      `SHQueryUserNotificationState()` 当时返回 2（QUNS_BUSY），正是系统在说
      "有全屏程序，别来打扰"。
    ★ 所以做法是"压着"：状态不是 5（ACCEPTS_NOTIFICATIONS）就先不弹、也不记
      "已提醒"，等回到桌面 / 退出游戏后的下一分钟再弹 —— 那才是他真能看见的时候。
    ★ 查不出来（老系统、接口异常）就当能弹：宁可弹早了，不能一辈子不弹。
    """
    if state is not None:          # 测试用：直接把状态值喂进来
        return state == QUNS_ACCEPTS_NOTIFICATIONS
    return notify_state() == QUNS_ACCEPTS_NOTIFICATIONS


def notify_state() -> int:
    """系统现在的通知状态（QUNS_* 那一串数字）。查不出来按"可以弹"处理。"""
    try:
        st = ctypes.c_int()
        if shell32.SHQueryUserNotificationState(ctypes.byref(st)) != 0:
            return QUNS_ACCEPTS_NOTIFICATIONS
        return int(st.value)
    except Exception:
        return QUNS_ACCEPTS_NOTIFICATIONS


# ── 等"挡着屏幕的那个程序"关掉 ─────────────────────────
# ★ 抄的是 psutil 的 Windows 实现（psutil/_psutil_windows.c 里的 wait()）：
#   OpenProcess(SYNCHRONIZE) → WaitForSingleObject → CloseHandle。
#   三条系统调用就够，不值得为这一件事打破"零第三方依赖"。
# ★ 那份 C 源码注释里点出的三个坑，一起抄过来：
#   ① **必须显式写 argtypes/restype** —— 句柄是指针宽度，默认的 c_int 会把
#      64 位句柄截断，于是 WaitForSingleObject 拿着无效句柄永远超时；
#   ② **OpenProcess 失败就是"进程已经没了"**（同一用户下打不开只可能因为它死了），
#      当结果返回，不要当异常抛；
#   ③ **分片等待**（每 2 秒回来一次），托盘退出时才收得回来；用 INFINITE 会把
#      线程钉死在那，连进程都关不掉。
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.CloseHandle.argtypes = [wt.HANDLE]      # 顺手修掉：原来没声明，
kernel32.CloseHandle.restype = wt.BOOL           # 传进去的句柄在 64 位下会被截断
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD


def foreground_pid() -> int:
    """前台窗口属于哪个进程；取不到返回 0。"""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def process_alive(pid: int) -> bool:
    """这个进程还在不在。"""
    if not pid:
        return False
    h = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return False             # 打不开 = 已经没了
    try:
        return kernel32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(h)


def wait_process_exit(pid: int, stop=None, slice_s: float = 2.0) -> bool:
    """等 pid 结束：结束了返回 True，被 stop 叫停返回 False。

    ★ 句柄绑的是"那个进程实例"，不是那个号码 —— 之后这个 PID 被别的程序复用，
      也不会让我们误以为"游戏已经关了"。这一点是 OpenProcess 的语义给的。
    """
    h = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return True              # 还没开始等，它就已经没了
    try:
        while True:
            rc = kernel32.WaitForSingleObject(h, int(slice_s * 1000))
            if rc == WAIT_OBJECT_0:
                return True
            if rc != WAIT_TIMEOUT:
                return True      # 出错就当它没了：宁可弹早，不可一辈子不弹
            if stop is not None and stop.is_set():
                return False
    finally:
        kernel32.CloseHandle(h)


def toast_enabled() -> bool:
    """Windows 的「通知」总开关是不是开着。

    ★ 为什么必须先问这一句（2026-11-05 深夜实测）：
      这台机器 `ToastEnabled = 0` —— 系统通知被全局关掉了。
      这时候 `Shell_NotifyIcon(NIF_INFO)` **照样返回成功**，屏幕上一点动静都没有。
      只信返回值就会交付一个"每天都在弹、他一辈子没见过"的功能。
    ★ 关掉的人多半是故意的（不想被打扰），所以这里不擅自改注册表，
      只是据此换一条路：自己画卡片（见 Tray.popup）。
    """
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\PushNotifications") as k:
            return bool(winreg.QueryValueEx(k, "ToastEnabled")[0])
    except Exception:
        return True      # 读不到就别挡着自己，按"能弹"处理


def taskbar_rect():
    """底部任务栏的矩形；读不到 / 不在底部就返回 None。

    ★ 这台机器的任务栏是**自动隐藏**的，此刻它缩在屏幕下沿外面
      （实测 `Shell_TrayWnd = (0, 1078, 1920, 1118)`，只有 2 像素露头）。
      这种情况下「可用桌面」等于整块屏幕，光看工作区算不出任务栏占多高。
    """
    h = user32.FindWindowW("Shell_TrayWnd", None)
    if not h:
        return None
    r = wt.RECT()
    if not user32.GetWindowRect(h, ctypes.byref(r)):
        return None
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    th = r.bottom - r.top
    # 横贯整宽 + 高度合理 + 位于屏幕下半 → 认作"底部任务栏"
    if 20 <= th <= 200 and r.left <= 0 and r.right >= sw and r.top > sh // 2:
        return r
    return None


def work_area() -> wt.RECT:
    """卡片该贴的那块地 = 整块屏幕减掉底部任务栏。

    ★ 为什么不用现成的「可用桌面」（SPI_GETWORKAREA）：任务栏自动隐藏时，
      它把这个值报成整块屏幕。而鼠标一碰屏幕底部，任务栏就滑上来 ——
      正好盖住卡片的最后 40 像素，他点右下角的托盘图标就点到了我们的卡片上。
      所以这里自己再让开一条任务栏的高度。
    """
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    r = wt.RECT()
    if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
        r = wt.RECT(0, 0, sw, sh)
    bar = taskbar_rect()
    if bar:
        r.bottom = min(r.bottom, sh - (bar.bottom - bar.top))
    return r


def find_card_window(visible_only: bool = True):
    """找托盘开的那张补全小窗（Edge 应用模式，标题是 CARD_TITLE）。

    ★ 不能拿软件名去找：主界面窗口的标题是软件名，小窗的标题是「补一下」，
      两者是故意分开的 —— 混成一个，点「打开界面」就会把这张小卡片提到前面。
    ★ 刚开出来那一秒它是隐身的（等摆好位置才露脸），所以摆放那一路要
      `visible_only=False`，不然永远找不到它。
    """
    return find_ui_window(CARD_TITLE, visible_only=visible_only)


def card_target(h: int = 0):
    """卡片（不是窗口）该待的左上角坐标。

    ★ 摆位置和「它是不是已经待对了」共用这一份算法 —— 两处各算一遍的话，
      迟早会有一处跟着改、另一处没改，然后窗口一会出现一会儿又跳走。
    ★ 2026-11-06 深夜：这个坐标现在是**卡片**的角，不是窗口的角。窗口比卡片
      大一圈（Chromium 自己画的标题栏 + 几条边），那圈被裁掉了，见 `clip_card`。
    ★ `h` 是"这张卡实际多高"（2026-11-07 凌晨）：收尾那种卡会收矮，
      仍然贴着**屏幕底部**，所以 y 要按它自己的高算 —— 还按 CARD_H 算的话，
      卡会悬在半空，底下空出一截本该没有的东西。
    """
    wa = work_area()
    h = h or CARD_H
    return (max(0, wa.right - CARD_W - CARD_GAP),
            max(0, wa.bottom - h - CARD_GAP))


def card_is_placed(hwnd) -> bool:
    """窗口是不是已经"裁成就是那张卡"、而且正坐在右下角。

    ★ 只看窗口矩形已经不够了（2026-11-06 深夜）：窗口比卡片大一圈，
      真正的判据是"裁剪出来的那块"（region）是不是正好卡片大小、正好落位。
    ★ 对就别再动它（2026-11-06 晚）：每 SetWindowPos / ShowWindow 一次，
      Windows 都会重播一遍窗口动画 —— 本来端端正正的一张卡，被我们
      "纠正"一次反而闪了一下。
    """
    if not hwnd:
        return False
    rgn = gdi32.CreateRectRgn(0, 0, 0, 0)
    if not rgn:
        return False
    try:
        if user32.GetWindowRgn(hwnd, rgn) <= 0:
            return False                # 没裁过 = 还带着窗框
        box = wt.RECT()
        if not gdi32.GetRgnBox(rgn, ctypes.byref(box)):
            return False
    finally:
        gdi32.DeleteObject(rgn)
    r = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    x, y = card_target(box.bottom - box.top)
    # ★ 宽高留一点余量（±10）：视口偶尔会差几像素（标题栏高度在剥边框前后
    #   不一样），那是正常的，不该因此判定"没裁好"再折腾一次。
    # ★ 高不再跟 CARD_H 比（2026-11-07 凌晨）：收尾卡会收矮，比 CARD_H 矮是
    #   正常状态；只要不是矮成一条（< CARD_MIN_H）就认。
    return (abs((box.right - box.left) - CARD_W) <= 10
            and CARD_MIN_H - 10 <= (box.bottom - box.top) <= CARD_H + 10
            and abs((r.left + box.left) - x) <= 2
            and abs((r.top + box.top) - y) <= 2)


def force_foreground(hwnd) -> bool:
    """把焦点硬塞回某个窗口 —— 绕过 Windows 的"前台锁"。

    ★ 为什么不能只调 SetForegroundWindow（2026-11-06 深夜，查到的做法）：
      系统只允许"当前前台窗口的进程"或"刚收到过用户输入的进程"改前台。
      我们是个后台托盘，裸调基本返回 0、前台一动不动，日志里写着"还回去了"
      其实根本没还 —— 这比不还更糟，因为它让人以为问题解决了。
      `AttachThreadInput` 把自己的输入队列挂到当前前台窗口那个线程上，
      系统就当我们是一伙的，这时 `SetForegroundWindow` 才真的生效。
      做法照抄 ai-browser-bridge（那个项目为同一件事栽过：SW_SHOWNOACTIVATE
      挡不住 Chrome 抢前台，只能"抢了再还"）。
    ★ 挂上去之后一定要摘下来（finally 里那个 False）：不摘，两个线程的输入
      队列就一直连着，键鼠消息会互相串 —— 那是比抢焦点严重得多的问题。
    """
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.GetForegroundWindow() == hwnd:
        return True
    fg = user32.GetForegroundWindow()
    tid_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tid_me = kernel32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
    try:
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(tid_me, tid_fg, False)
    return user32.GetForegroundWindow() == hwnd


def _i32(v: int) -> int:
    """把 Python 整数收成有符号 32 位 —— 传窗口样式给 Win32 时必须是这个形状。"""
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def is_frameless(hwnd) -> bool:
    """这张窗还有没有系统画的标题栏 / 边框。"""
    if not hwnd:
        return False
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    return not (style & (WS_CAPTION | WS_THICKFRAME))


def strip_frame(hwnd) -> bool:
    """把小窗的标题栏和边框去掉，只留卡片本身。

    ★ 为什么不能只用 Chromium 的参数（2026-11-06 深夜，用户：「外面那个框多余」）：
      Edge 的 `--app` 窗口永远带一圈原生标题栏（标题 + − □ × 三颗按钮），
      没有"无边框"这个开关（`--kiosk` 是全屏，不是这个意思）。
      所以只能开出来之后自己改窗口样式：去掉 WS_CAPTION / WS_THICKFRAME /
      WS_SYSMENU / 最小化最大化，留下 WS_POPUP —— 内容从此铺满整个窗。
    ★ 返回 True 表示**真改过**：光 SetWindowLongW 不生效，调用方必须紧跟一次
      带 SWP_FRAMECHANGED 的 SetWindowPos，系统才会重算非客户区。
    """
    if not hwnd:
        return False
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    if not (style & (WS_CAPTION | WS_THICKFRAME)):
        return False                    # 已经没框了，别再碰（每碰一次都重绘一次）
    new = _i32((style & ~FRAME_BITS) | WS_POPUP)
    user32.SetWindowLongW(hwnd, GWL_STYLE, new)
    return True


def est_caption(hwnd) -> int:
    """Chromium 自绘标题栏大概有多高（100% 缩放时实测 30 像素）。

    ★ 这只是**估计**，用来在页面还没报出视口尺寸之前先裁一刀 ——
      真值在页面报上来之后由 `card_viewport` 反推（客户区高 − 视口高）。
      估计错了顶多让卡片边缘多/少几个像素，下一轮就被修回来。
    """
    dpi = 96
    try:
        dpi = int(user32.GetDpiForWindow(hwnd)) or 96
    except Exception:
        pass
    return int(round(CAPTION_EST * dpi / 96.0))


def card_viewport(hwnd):
    """页面报上来的视口尺寸 (宽, 高, 缩放)，没报就是 None。

    ★ 为什么非得问页面不可（2026-11-06 深夜）：Chromium 应用模式的窗口
      **自己画标题栏**（不是 Windows 画的）。实测：去掉 WS_CAPTION 之后
      客户区只从 414×392 变成 416×393 —— 那条 30 像素高的标题栏根本不在
      非客户区里，它在客户区里面。所以窗口样式怎么改都去不掉它，
      只能"把窗户裁小"（SetWindowRgn）把那一截切掉。要裁得准，就得知道
      视口多大、它从哪儿开始 —— 那是页面自己最清楚的事。
    ★ 走窗口标题传：托盘本来就在按标题找这张窗，不用为此改服务端。
    """
    m = re.search(r"(\d+)x(\d+)@([\d.]+)", card_text(hwnd))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), float(m.group(3)))


def card_text(hwnd) -> str:
    """读窗口标题。"""
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def card_want_h(hwnd) -> int:
    """页面说"这张卡其实只要这么高"（没说就是 0）。

    ★ 为什么让页面说（2026-11-07 凌晨，用户：「下面不要留这么一大片空白」）：
      "这一天没有空档要补了" 和 "空档都过了一遍" 这两种收尾卡只有三四行字，
      实测内容 127 像素高，而窗口是 400 —— 下面 270 像素全是照片背景。
      只有页面知道内容实际多高，它把数字挂在窗口标题上（和视口尺寸一起报），
      托盘照着收矮，不用去猜。
    """
    m = re.search(r"·fit(\d+)", card_text(hwnd))
    return int(m.group(1)) if m else 0


def card_wants_full(hwnd) -> bool:
    """页面说"我这张是满高的那张"（标题上有 `·full`）。

    ★ 干什么用（2026-11-07 凌晨，第五十九层）：开窗时按"有没有空档"预判了高度
      （见 `card_aim_h`），万一下面的情况和预判不一样（比如状态是刚查的、
      页面这边已经补完最后一段），页面会明说"我要满高"，这里把它长回去。
      没有这一条，预判错了就是**内容被裁掉**——比闪一下糟得多，而且看不出原因。
    """
    return "·full" in card_text(hwnd)


def card_aim_h(status) -> int:
    """开窗之前就定下来：这张卡该按多高开（纯函数，好测）。

    ★ 为什么要有这一条（2026-11-07 凌晨，用户：「还是会闪一下，你要从根源上修」）：
      闪的根源不是"收矮收得慢"，是**窗口先按 400 开出来、再改小** ——
      只要开的时候不对，怎么补都是一次闪。
      而"这张卡多高"这件事，开窗之前其实查得出来：窗口里画哪张卡，
      取决于这一天还有没有空档要补（`/api/fill` 的 gaps），
      没空档 ⇒ 页面画的就是那张四行字的收尾卡（`app.js` 的 `fillNothing`），
      它只要 128 高。既然查得到，就别先开错了再改。
    ★ `status` 是 `/api/fill?date=` 的返回；拿不到（服务没起来）就当"要填空档"，
      按满高开 —— 宁可多留点空，也不能把要填的卡裁掉半截。
    """
    if status and not (status.get("gaps") or []):
        return CARD_SHORT_H
    return CARD_H


def card_metrics(hwnd):
    """量这一个窗口：位置、大小、客户区、（客户区相对窗口的）偏移。

    ★ 为什么要一次量齐：这几个数必须来自**同一时刻**。分几次量，中间窗口
      被 Chromium 改一下大小，算出来的位置就飘了。
    """
    wr, cr, pt = wt.RECT(), wt.RECT(), wt.POINT(0, 0)
    if not user32.GetWindowRect(hwnd, ctypes.byref(wr)):
        return None
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return {
        "x": wr.left, "y": wr.top,
        "w": wr.right - wr.left, "h": wr.bottom - wr.top,
        "offx": pt.x - wr.left, "top": pt.y - wr.top,
        "cw": cr.right, "ch": cr.bottom,
    }


def card_size_delta(vp, want_h=None):
    """按页面报的视口算"窗口还要改多大"：返回 (dw, dh)。

    ★ 单独拎出来是因为它是这件事里唯一能出错又没法靠眼睛看出来的部分
      （差值的正负、`want_h` 的上下限），拎成纯函数才好测。
    """
    vpw = int(round(vp[0] * vp[2]))
    vph = int(round(vp[1] * vp[2]))
    target_h = CARD_H if not want_h else max(CARD_MIN_H, min(CARD_H, want_h))
    return CARD_W - vpw, target_h - vph


def resize_card(hwnd, vp, want_h=None) -> bool:
    """按"视口差多少"改窗口大小。改了返回 True。

    ★ 为什么用差值而不是算一遍标题栏多高（2026-11-06 深夜实测踩的）：
      窗口高多少，视口就高多少，一一对应。算"客户区高 − 视口高"去反推，
      一旦那次的视口数字是上一次窗口留下的，就永远差几像素，来回抖。
      用差值：想要 400、现在 390，窗口就加 10 —— 一步到位，不用知道标题栏多高。
    ★ `want_h`（2026-11-07 凌晨）：这张卡其实只要这么高（见 `card_want_h`）。
      默认还是 CARD_H，也就是"要填空档"那张卡的满高。
    ★ 变矮的时候把窗口**往下挪同样多**：卡片永远贴着屏幕底部，矮下来的该是
      上面那一截。不挪的话卡片会先悬在半空、再被 `clip_card` 拽回底部，
      屏幕上就看得见跳一下。
    """
    m = card_metrics(hwnd)
    if not m:
        return False
    dw, dh = card_size_delta(vp, want_h)
    if abs(dw) <= 1 and abs(dh) <= 1:
        return False
    return bool(user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST),
                                    m["x"], m["y"] - dh,
                                    m["w"] + dw, m["h"] + dh,
                                    SWP_NOACTIVATE))


def clip_card(hwnd, vp=None) -> bool:
    """把窗口裁成"就是那张卡片"：去框 → 摆到右下角 → 只留视口那一块。

    ★ 为什么非得裁（2026-11-06 深夜，用户：「只留中间红色矩形的内容，
      外面那个框多余」）：`--app` 窗口顶上那条「补一下 − □ ×」是 Chromium
      自己画的，改窗口样式去不掉（实测去掉 WS_CAPTION 之后客户区只大了
      1 像素 —— 那条标题栏根本不在非客户区里，它在客户区里面）。
      能让它消失的只有一种办法：把窗口裁到只剩视口那一块（SetWindowRgn）。
      裁掉的部分连点击都收不到，屏幕上和"根本没有那个框"一样。
    ★ 视口贴着客户区**底部**算（`ch - vph`），不是"顶部 + 标题栏高度"：
      标题栏在顶上，内容从它下面一直铺到底，所以从底下量永远不会错。
    ★ `vp` 给了就用真值；没给就按 `est_caption` 估（页面还没报数时先遮一下）。
    ★ 不在这里 SHOWWINDOW：露脸归调用方管（要"显示但不当前台"）。
    """
    if not hwnd:
        return False
    if strip_frame(hwnd):
        # 样式改完必须让系统重算一次非客户区，客户区才是真的大小。
        m = card_metrics(hwnd)
        if not m:
            return False
        user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST),
                            m["x"], m["y"], m["w"], m["h"],
                            SWP_NOACTIVATE | SWP_FRAMECHANGED)
    m = card_metrics(hwnd)
    if not m:
        return False
    if vp:
        vpw = min(m["cw"], int(round(vp[0] * vp[2])))
        vph = min(m["ch"], int(round(vp[1] * vp[2])))
    else:
        vpw = m["cw"]
        vph = max(0, m["ch"] - est_caption(hwnd))
    rx, ry = m["offx"], m["top"] + m["ch"] - vph     # 视口贴着客户区底部
    tx, ty = card_target(vph)
    ok = user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST),
                             tx - rx, ty - ry, m["w"], m["h"],
                             SWP_NOACTIVATE)
    rgn = gdi32.CreateRectRgn(rx, ry, rx + vpw, ry + vph)
    if rgn:
        user32.SetWindowRgn(hwnd, rgn, True)     # 成功之后系统接管这个 region
    return bool(ok)


def wait_viewport(hwnd, differ=None, tries: int = 100):
    """等页面报出视口尺寸。`differ` 给了就等到它**变**了（上一份是旧的）。"""
    for _ in range(tries):
        vp = card_viewport(hwnd)
        if vp and (not differ or (vp[0], vp[1]) != (differ[0], differ[1])):
            return vp
        time.sleep(0.02)
    return None


def place_card(hwnd) -> bool:
    """估着裁一刀（页面还没报视口尺寸时先遮住那圈窗框）。"""
    return clip_card(hwnd, None)


class Runtime:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.port = int(cfg.get("server_port", 45231))
        self.recorder = None
        self.server = None
        self._logs = {}          # 文件名 -> 已打开的文件对象，不重复开
        self._last_restart = 0.0
        self._reloading = False  # 手动重载进行中：别让自动健康检查插一脚
        # 弹系统通知的本事在 Tray 身上（只有它手里有窗口句柄和图标）。
        # Runtime 里留一个口子：Tray.create() 成功后把它接到这儿。
        # 没接上（托盘没挂起来）时，_remind_once 走"打开界面"那条老路。
        self.notifier = None
        # 上一轮因为"全屏/忙"压下来的那件事。只用来少写重复日志，
        # 判断该不该弹看 can_notify()，不看这个。
        self._busy_key = ""
        # 自动开出来的小窗编号：每开一张 +1，上一张的观察线程见到编号变了就自己走
        self._card_seq = 0
        # 上一次开小窗的时刻：窗口从启动到"真的能被看见"要一秒多，
        # 这段时间里 find_card_window 还找不到它 —— 靠这个说"正在开，别再来一张"
        self._card_opened_at = 0.0
        # 这一张开窗时打算有多高（见 `card_aim_h`）：`_place_card_soon` 照它去裁
        self._card_aim = CARD_H
        # 开卡之前前台是哪只手：小窗要是把它抢走了，照这个还回去
        self._card_prev_fg = 0
        # 因为"已经有一张卡开着"而在等的那条提醒（同样只用来少写重复日志）
        self._card_wait_key = ""
        # 挡着屏幕的那个进程（全屏游戏），和"它一关就立刻再查一遍"的闹钟。
        # 用户 2026-11-06 深夜的原话：「等待这个游戏进程关闭的时候」——
        # 所以压着的时候不靠每分钟轮询，而是盯着这个 pid，它一没就叫醒（见 _hold_until_exit）。
        self._hold_pid = 0
        self._hold_stop = None
        self._hold_wake = threading.Event()
        # 弹出去的那条通知是哪种：补全（"fill"）还是英文提醒（"english"）。
        # 点通知时靠它决定该去开补全小窗还是去亮英文名卡（见 Tray._deliver）。
        self._notify_kind = "fill"

    def _py(self) -> str:
        """优先用 pythonw.exe，保证子进程不会弹黑窗口。"""
        exe = sys.executable
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        return cand if os.path.isfile(cand) else exe

    def _logfile(self, name: str):
        """同一个日志只开一次句柄。

        重载采集器会反复要 recorder.log；每次都新开一个的话，
        一天重载几十次就攒下几十个句柄，最后写出来的日志顺序还是乱的。
        """
        f = self._logs.get(name)
        if f is not None and not f.closed:
            return f
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, name)
        # 超过 2MB 就轮转一次，不然一年下来能堆很大
        try:
            if os.path.getsize(path) > 2 * 1024 * 1024:
                os.replace(path, path + ".1")
        except OSError:
            pass
        f = open(path, "a", encoding="utf-8", buffering=1)
        self._logs[name] = f
        return f

    def _clear_stale(self) -> None:
        """上一条命没死透的采集器：发个停止信号让它自己收尾，别让它俩同时记。"""
        try:
            with open(STOP_FILE, "w", encoding="utf-8") as f:
                f.write("stop")
        except OSError:
            return
        time.sleep(1.5)
        try:
            os.remove(STOP_FILE)
        except OSError:
            pass

    def _spawn_server(self) -> None:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.server = subprocess.Popen(
            [self._py(), os.path.join(ROOT, "ui", "server.py")],
            cwd=ROOT, creationflags=flags, stdin=subprocess.DEVNULL,
            stdout=self._logfile("server.log"), stderr=subprocess.STDOUT,
        )

    def _spawn_recorder(self) -> bool:
        """起采集器。已经有别的采集器在记就不起，返回 False。

        为什么不让两个一起跑：两个进程都写同一天的 jsonl，记录会重复、时长翻倍；
        更要命的是新起的那个 `resurrect()` 会把文件里"进行中"的当成自己的，
        退出时替它封口 —— 2026-10-29 真出过一次错账（结束时间被写早）。
        """
        if recorder_running_elsewhere():
            log("[!] 已经有一个采集器在记（不是这个托盘起的），不重复启动")
            self.recorder = None
            return False
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.recorder = subprocess.Popen(
            [self._py(), os.path.join(ROOT, "collector", "recorder.py")],
            cwd=ROOT, creationflags=flags, stdin=subprocess.DEVNULL,
            stdout=self._logfile("recorder.log"), stderr=subprocess.STDOUT,
        )
        return True

    def start(self) -> None:
        os.makedirs(LOG_DIR, exist_ok=True)
        self._clear_stale()

        self._spawn_server()
        if wait_port(self.port, 10):
            if port_owner(self.port) == "ours":
                log(f"界面服务就绪 :{self.port}")
            else:
                log(f"[!] 端口 {self.port} 上跑的不是时间日记（被别的程序占了），"
                    f"界面打不开。到设置里把 server_port 换一个")
        else:
            log(f"界面服务没起来（端口 {self.port}），看 logs/server.log")

        if self._spawn_recorder():
            log(f"采集器已启动 pid={self.recorder.pid}")

    def reload_recorder(self, rid: str = "") -> bool:
        """让采集器按新配置重新开张。

        为什么不直接杀掉重开：采集器内存里记着"每个程序从几点开始"，
        一刀切会把最后一段丢掉。所以先写 .stop 让它自己收尾写盘
        （它每 0.5 秒看一次这个文件），等它退干净了再拉起新的。
        """
        if self._reloading:
            log("已经有一个重载在跑，这次跳过")
            return False
        self._reloading = True
        t0 = time.time()
        try:
            try:
                with open(STOP_FILE, "w", encoding="utf-8") as f:
                    f.write("reload")
            except OSError as e:
                log(f"写停止信号失败：{e}")
                self._write_receipt(rid, False, time.time() - t0, "写停止信号失败")
                return False

            if self.recorder is not None and self.recorder.poll() is None:
                try:
                    self.recorder.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    log("采集器 10 秒没收尾，强制结束（最后一段可能丢）")
                    self.recorder.terminate()
                    try:
                        self.recorder.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.recorder.kill()
            try:
                os.remove(STOP_FILE)
            except OSError:
                pass

            if not self._spawn_recorder():
                self._write_receipt(rid, False, time.time() - t0,
                                    "有一个采集器正在记（多半是手工起的），先把它关掉再点")
                return False
            self._last_restart = time.time()
            sec = time.time() - t0
            log(f"采集器已重载 pid={self.recorder.pid}，用时 {sec:.1f} 秒")
            self._write_receipt(rid, True, sec)
            return True
        except Exception as e:
            log(f"重载失败：{e}")
            self._write_receipt(rid, False, time.time() - t0, str(e))
            return False
        finally:
            self._reloading = False

    def _write_receipt(self, rid: str, ok: bool, sec: float, err: str = "") -> None:
        """写回执。界面正轮询这个文件，凭 id 认出是不是它自己发的那一次。"""
        payload = {"id": rid, "ok": ok, "sec": round(sec, 2), "at": time.time()}
        if err:
            payload["error"] = err
        try:
            tmp = RESTARTED_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, RESTARTED_FILE)   # 原子写，界面不会读到半个文件
        except OSError as e:
            log(f"写重启回执失败：{e}")

    def poll_signals(self) -> None:
        """看界面有没有递重启请求。由托盘定时器每 2 秒调一次。"""
        if self._reloading:
            return
        # 顺手收拾过期回执：界面刷新走人了，那份回执没人来读
        try:
            if time.time() - os.path.getmtime(RESTARTED_FILE) > 120:
                os.remove(RESTARTED_FILE)
        except OSError:
            pass

        # ★ 先原子地"取走"再解析，不能"先读后删"。
        #   先读后删的话，同一份请求可能被处理两次（读完了、还没删，
        #   下一轮又读一遍），表现是采集器被连着重启两回。
        taken = RESTART_FILE + ".taken"
        try:
            os.replace(RESTART_FILE, taken)   # 源文件不存在会抛错，天然去重
        except OSError:
            return
        try:
            with open(taken, "r", encoding="utf-8") as f:
                req = json.load(f)
        except (OSError, ValueError):
            return
        finally:
            try:
                os.remove(taken)
            except OSError:
                pass

        rid = str(req.get("id") or "")
        log(f"界面请求重载采集器（id=…{rid[-6:]}）")
        # 不能在这个线程里等 10 秒 —— 这里是托盘的消息循环，
        # 卡住连右键菜单都点不动。丢给后台线程。
        threading.Thread(target=self.reload_recorder, args=(rid,), daemon=True).start()

    def _restart(self, which: str) -> None:
        if which == "server":
            log("server 掉了，重新拉起")
            self._spawn_server()
        elif self._spawn_recorder():
            log("recorder 掉了，重新拉起")

    def health(self) -> None:
        if self._reloading:
            return          # 正在按用户的意思重载，别把它当成"掉了"
        now = time.time()
        if now - self._last_restart < 30:
            return  # 别疯狂重启
        if self.recorder is None or self.recorder.poll() is not None:
            self._restart("recorder")
            self._last_restart = now
        if self.server is None or self.server.poll() is not None:
            self._restart("server")
            self._last_restart = now

    def stop(self) -> None:
        # 先温和地叫停采集器，让它把最后一段写进文件；等不到再硬杀
        try:
            with open(STOP_FILE, "w", encoding="utf-8") as f:
                f.write("stop")
        except OSError:
            pass
        if self.recorder is not None and self.recorder.poll() is None:
            try:
                self.recorder.wait(timeout=10)
                log("采集器已正常收尾")
            except subprocess.TimeoutExpired:
                log("采集器 10 秒没退出，强制结束（最后一段可能丢）")
                self.recorder.terminate()
        if self.server is not None and self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
        for f in self._logs.values():
            try:
                f.close()
            except Exception:
                pass
        try:
            os.remove(STOP_FILE)
        except OSError:
            pass

    def open_ui(self, fill: str = "", names: str = "") -> None:
        """打开界面。`fill` 给了就带上「要补哪一天」，见 remind_fill()；
        `names` 给了就带上「要改哪天的英文名」（2026-12-17 加，见 open_english）。

        ★ URL 里的 ?fill=YYYY-MM-DD / ?date=…&names=1 只管**这一次打开**：
          窗口已经开着的时候，这句话到不了页面（那只是把旧窗口提到前面，
          不会重新导航），那种情况由 remind_fill() / open_english() 递的
          pending 生效。
        """
        name = self.cfg.get("app_name", "时间日记")
        hwnd = find_ui_window(name)
        if hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            if names:
                self._post_names_pending(names)
            return
        url = f"http://127.0.0.1:{self.port}"
        if fill:
            url += f"/?fill={fill}"
        elif names:
            # app.js 里那个 ?names= 调试入口本来就会「切到那天 + 亮出英文名卡」
            url += f"/?date={names}&names=1"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        edge = find_edge()
        if edge and self.cfg.get("open_browser_app_mode", True):
            subprocess.Popen([edge, f"--app={url}", "--window-size=980,720"],
                             creationflags=flags)
        else:
            os.startfile(url)

    def _pick_fill_date(self) -> str:
        """现在该补哪一天：昨天欠着就昨天，今天到点了就今天，都没有就空。

        ★ 从 `remind_fill` 里抽出来的（2026-11-06 晚第四十一轮）：
          试弹那个菜单项也要拿同一份判断，两处各写一遍迟早会不一致。
        """
        # ★ 2026-11-07：今天 = 从 day_start 算起（凌晨一点还是"昨天"）。
        #   同一份定义在 ui/dayclock.py，别在这儿再写一次 strftime。
        now = datetime.now()
        today = dayclock.today(self.cfg, now)
        yest = dayclock.shift(today, -1)
        st = self._fill_status(yest)
        if st and st.get("missed"):
            return yest
        st = self._fill_status(today)
        if st and (st.get("due") or st.get("gaps")):
            return today
        return ""

    def remind_fill(self, date: str = "", fallback: bool = True,
                    quiet: bool = False) -> bool:
        """把补全那张卡端到屏幕右下角。返回"卡开出来了没有"。

        ★ `fallback=False` 给 `_remind_once` 用：卡开不出来时不要在这里顺手
          打开主界面 —— 那边要先补一条通知（还能点），再由它决定怎么收场。
          两处都兜底就会"既打开界面又弹通知"，顺序还乱。

        他点了那条通知：把补全那张卡端到屏幕右下角。

        用户 2026-11-06 两次追问，把路走直了：
          ① 「点右下角打开页面补全之后并没有给我前一天时间段让我补」——
             点了通知只打开了首页，页面不知道他是从通知来的。
          ② 「点开始补全后直接把图片这个放在桌面右下角，而不是先打开这个界面，
             出现这个界面的右下角」—— 为了填一段十分钟的空档，不该先甩给他
             一整张记录表。

        所以现在是：**先开小窗**。开不出来（没装 Edge / 关掉了应用模式）
        才退回"打开界面 + 递一句话给页面"。

        `date` 空的时候（老路径 / 试弹）由这里现算：昨天欠着就补昨天，
        今天到点了就补今天。宁可按当前实情算，也不去猜那条通知是哪一条。
        """
        if not date:
            date = self._pick_fill_date()
        if date and self.open_fill_card(date):
            if not quiet:      # 自动提醒那条路自己会写一行带"为什么"的日志，别重复
                log(f"补全提醒：直接在屏幕右下角开了小窗（{date}）")
            return True
        if not fallback:
            return False
        if date:
            self._post_pending(date)
        self.open_ui(fill=date)
        return False

    def _post_pending(self, date: str) -> bool:
        """跟本机服务说一句「他要补这一天」。服务没起来就算了，界面照样开。"""
        try:
            body = json.dumps({"date": date}).encode("utf-8")
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.request("POST", "/api/fill/pending", body,
                         {"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return resp.status == 200
        except Exception as e:
            log(f"递「要补哪一天」失败：{e}")
            return False

    def _post_names_pending(self, date: str) -> bool:
        """跟本机服务说一句「他要改这天的英文名」（2026-12-17）。
        窗口本来开着时，网址带不到页面 —— 靠这句话让页面 focus 时去取。"""
        try:
            body = json.dumps({"date": date}).encode("utf-8")
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.request("POST", "/api/names/pending", body,
                         {"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return resp.status == 200
        except Exception as e:
            log(f"递「要改哪天英文名」失败：{e}")
            return False

    def open_english(self, date: str = "") -> None:
        """点了那条英文提醒：打开界面，翻到那一天并亮出「英文名改中文」卡。

        走的就是 open_ui(names=...) —— 网址 ?date=…&names=1 是页面本来就有的
        入口（先切日期、再问服务端要英文名状态、有才弹卡），不另写一套。
        那天要是没有英文名了（比如他刚在别处改完），页面只是翻到那一天。
        """
        if not date:
            date = dayclock.today(self.cfg, datetime.now())
        self.open_ui(names=date)

    # ── 补全小窗：把那张卡开到屏幕右下角（2026-11-06） ──────────────
    #
    # 用户原话：「点开始补全后直接把图片这个放在桌面右下角，而不是先打开这个
    # 界面，出现这个界面的右下角」。
    #
    # 上一版是"点通知 → 打开整个界面 → 界面右下角浮出那张卡"。卡是对的，
    # 位置不对：为了填一段十分钟的空档，先甩给他一整张记录表。
    #
    # 现在这条路是：Edge 应用模式开一个 430×430 的无地址栏小窗，指向
    # `/?fill=<日期>&mini=1`，页面只画那张卡（见 app.js 的 MINI），
    # 再由 SetWindowPos 钉到可用桌面的右下角、置顶。

    def open_fill_card(self, date: str = "") -> bool:
        """在屏幕右下角开一张补全卡片。开不出来返回 False（调用方走老路）。"""
        if not date:
            return False
        edge = find_edge()
        if not (edge and self.cfg.get("open_browser_app_mode", True)):
            return False            # 没有 Edge：只能退回"打开主界面"
        old = find_card_window()
        if old:
            # 上一张还开着（他补到一半去干别的了）：先收掉再开。
            # 不这么做，Chromium 会把旧窗口提到前面，而那张里是**上一次**那天。
            # 0.4 秒而不是 0.25：小窗现在跑在独立的 profile 上，进程退干净之前
            # 那份目录是锁着的，抢着开会让新进程直接转交给旧窗口。
            user32.PostMessageW(old, WM_CLOSE, 0, 0)
            time.sleep(0.4)
        url = f"http://127.0.0.1:{self.port}/?fill={date}&mini=1"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        # ★ 窗口要比卡片大一圈（Chromium 自己画的标题栏 + 三条边），
        #   那一圈开出来之后会被裁掉，见 `clip_card`。这里先估着给，
        #   等页面报出视口尺寸再修准 —— 命令行给对了，窗口第一次出现
        #   就已经在右下角，屏幕上不会看到它跳。
        sc = 1.0
        try:
            sc = (int(user32.GetDpiForWindow(0)) or 96) / 96.0
        except Exception:
            pass
        cap = int(round(CAPTION_EST * sc))
        bezel = int(round(7 * sc))
        # ★ 开窗之前就把高度定下来（2026-11-07 凌晨，第五十九层）：
        #   上一版一律按 CARD_H 开、等页面量完再收矮 —— 收对了，但他先看见
        #   一张 400 高的空窗、再看它缩上去，就是"还是会闪一下"。
        #   现在先查这一天还有没有空档（`card_aim_h`）：没有就是收尾卡，直接矮开。
        aim = card_aim_h(self._fill_status(date))
        win_w, win_h = CARD_W + bezel * 2, aim + cap + bezel
        tx, ty = card_target(aim)
        x, y = tx - bezel, ty - cap
        # ★ 独立 profile 是这一轮的关键（2026-11-06 晚，用户第四十轮）：
        #   它让 Edge 另起一个进程，于是下面那两个窗口参数**真的生效**，
        #   小窗一开始就长在右下角 —— 屏幕上不会再出现"左边闪一下"。
        try:
            os.makedirs(CARD_PROFILE, exist_ok=True)
        except OSError:
            pass                # 建不出来就照旧：靠 _place_card_soon 事后搬
        # ★ 不再"隐身启动"（2026-11-06 深夜第四十二轮，用户：「不能直接就放到
        #   右下角吗，去网上查」）。查完 + 实测两条：
        #   ① 位置压根不靠隐身 —— 带不带 SW_HIDE，窗口第一帧都是 (1478,628)，
        #      因为独立 profile 让 `--window-position` / `--window-size` 真的生效
        #      （这是网上公认唯一的办法，见 crbug 178104 第 9、11 条与
        #      chromium-discuss 官方答复：Chrome 已经在跑时，命令行只有 URL 会被采纳，
        #      要另起一个进程必须给它自己的 `--user-data-dir`）。
        #   ② 隐身也挡不住抢前台 —— 实测两种开法都是"它成了前台"，SW_HIDE 只是
        #      把"看得见的抢"变成"看不见也抢"，还多背一个风险：窗口的可见性变成
        #      我们的责任，万一 `_place_card_soon` 没跑起来，卡片永远不出现
        #      （实测隐身启动后 4 秒内一直是"可见=0"）—— 那是最难查的静默失败。
        #   所以：直接开，抢了前台就还回去（`_give_back_focus`，用 AttachThreadInput）。
        self._card_prev_fg = user32.GetForegroundWindow()
        try:
            subprocess.Popen([
                edge, f"--app={url}",
                f"--window-size={win_w},{win_h}",
                f"--window-position={x},{y}",
                f"--user-data-dir={CARD_PROFILE}",
                "--no-first-run", "--no-default-browser-check",
            ], creationflags=flags)
        except OSError as e:
            log(f"补全小窗开不起来：{e}")
            return False
        self._card_seq += 1
        self._card_opened_at = time.time()
        self._card_aim = aim             # `_place_card_soon` 照这个高度去裁
        threading.Thread(target=self._place_card_soon, daemon=True).start()
        threading.Thread(target=self._watch_card, args=(self._card_seq,),
                         daemon=True).start()
        return True

    def _watch_card(self, seq: int) -> None:
        """自动开出来的小窗：一直没人碰就自己收掉。

        ★ 为什么要有这一条（2026-11-06 晚第四十一轮）：这张卡以前只有他点通知
          才出现，收不收由他；现在到点自己冒出来、还是置顶的，没人管它就会在
          屏幕右下角过夜 —— 这正是他几天前抱怨过的"我的右下角被占住了"。
        ★ 判据只有一个：**连续 `CARD_IDLE_MAX_S` 秒没被点到**（窗口不在前台）。
          他正在填的时候窗口就在前台，计时一直归零；去干别的活儿并且过了
          半小时，才算"这张卡他已经不需要了"。
        ★ 编号（`seq`）变了就退出：那时候屏幕上已经是另一张卡，不该由这只线程
          来收 —— 否则新卡刚开出来就被上一轮的计时器关掉。
        """
        t0 = time.time()
        hwnd = 0
        last_fg = t0
        fit_since = 0.0          # 这张卡从什么时候开始报"我只要这么高"（= 收尾卡）
        while True:
            time.sleep(CARD_WATCH_SEC)
            if seq != self._card_seq:
                return
            cur = find_card_window()
            if not cur or (hwnd and cur != hwnd):
                return                  # 他自己关掉了（或者换了新卡）
            if not hwnd:
                hwnd = cur              # 第一次看见它
                last_fg = time.time()
            # 先看一眼"内容是不是比窗口矮了" —— 补完最后一段那张卡只活三四秒，
            # 放到后面（等 idle 判完）就来不及收了。
            # ★ 头三秒不插手：那会儿 `_place_card_soon` 正在裁边框、对大小，
            #   两条线程同时改同一个窗口会互相盖掉（它自己那一步会收矮）。
            if time.time() - self._card_opened_at > 3.0:
                self._sync_card(hwnd)
            # ★★ 收尾卡由托盘来收（2026-11-08）。
            #   用户："我补完空余时间之后，还是显示这个" —— 截图里那张
            #   「补了 1 段」一直挂在屏幕上，"正在重写日记…"那行也没消，
            #   可日记 33 秒前就写好了。
            #   根子：页面自己收这张卡**只靠 setTimeout**，而窗口被压在游戏后面
            #   （或者被别的窗口盖满）时，Chromium 会把定时器掐住 —— 页面想收，
            #   收不动。托盘这条线程是 Python 的，不受浏览器那套管，所以这里补一道：
            #   页面报 `·fitNNN`（"我只要这么高" = 收尾卡，上面没有输入框）超过
            #   CARD_DONE_MAX_S 秒，就当它已经说完了，替他关掉。
            #   ★ 只认 fit，不认 full：正在填的那张报 `·full`，绝不能关。
            want = card_want_h(hwnd) if time.time() - self._card_opened_at > 3.0 else 0
            if want:
                if not fit_since:
                    fit_since = time.time()
                elif time.time() - fit_since >= CARD_DONE_MAX_S:
                    log(f"收尾卡摆了 {int(time.time() - fit_since)} 秒还没走，替他收掉")
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                    return
            else:
                fit_since = 0.0
            if user32.GetForegroundWindow() == hwnd:
                last_fg = time.time()   # 正在用它，重新计时
                continue
            idle = time.time() - last_fg
            if idle < CARD_IDLE_MAX_S:
                continue
            log(f"补全小窗连续 {int(idle)} 秒没人碰，自己收掉")
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return

    def _card_busy(self) -> bool:
        """屏幕上是不是已经有一张补全小窗（含"正在开、还没露脸"的那一秒多）。

        ★ 只问 find_card_window 不够：窗口从 Popen 到可见要 1 秒左右，这段时间
          它还是个隐身的 Chromium 窗口。一秒钟里连着提醒两件事（昨天 + 今天）
          就会开两张 —— 后一张把前一张顶掉，他看见屏幕上闪两下。
        """
        if find_card_window():
            return True
        return (time.time() - self._card_opened_at) < CARD_STARTUP_S

    def _place_card_soon(self, tries: int = 400) -> None:
        """等窗口长出来 → 裁成"就是那张卡片" → 还焦点。

        ★ 为什么还要有这么一条线程（2026-11-06 深夜）：窗口开出来之后有两件事
          必须有人做 —— **裁掉 Chromium 自己画的标题栏**（`clip_card`）、
          **把被抢走的前台还回去**（`_give_back_focus`）。都不是"开窗命令行"
          能交代的，只能等窗口真存在了再动手。

        ★ 2026-11-06 晚的老故事（留着，别再踩）：「每次点一下这个，屏幕左边
          会闪一下界面」—— Edge 已在跑时命令行给的大小/位置全被忽略，窗口先
          在左上角以 945×1060 露一次脸。后来靠"独立 user-data-dir 让参数生效"
          解决了（实测窗口一出现就在右下角）。

        ★ 400 × 0.02 = 8 秒。Edge 冷启动（开机后第一次）要两三秒，
          余量是给"磁盘还在忙"留的。
        """
        hwnd = 0
        for _ in range(tries):
            time.sleep(0.02)
            hwnd = find_card_window(visible_only=False)
            if hwnd:
                break
        if not hwnd:
            log("补全小窗没等到窗口（8 秒）")
            return

        # ① 先估着裁一刀。页面还要一两秒才画出来，不能让他先看见那圈窗框 ——
        #    所以拿到句柄的第一时间就裁，不等页面。
        place_card(hwnd)
        self._give_back_focus(hwnd)      # 它一出现就把前台揽过去了，先还

        # ② 等页面把视口尺寸报上来，把窗口改成"视口正好 CARD_W×aim"。
        #    ★ 为什么要几轮（2026-11-06 深夜实测）：Chromium 那条自绘标题栏在
        #      "带原生边框"和"被剥掉边框"两种状态下**高度不一样**（24 / 30），
        #      所以页面第一次报的数（剥边框之前量的）不能直接用。
        #      按差值改一次大小 → 页面重排 → 再报一次，第二次就对上了。
        #    ★ 必须等到"变了的那个数"再裁（`wait_viewport(differ=...)`）：
        #      改完大小立刻读，读到的还是旧数，裁出来就会多出几个像素。
        #    ★ aim 而不是 CARD_H（2026-11-07 凌晨，第五十九层）：开窗时如果是
        #      照着收尾卡矮着开的（`card_aim_h`），这里还按 400 对齐的话，
        #      等于刚开出来又把它拉回满高 —— 白改一场。
        aim = getattr(self, "_card_aim", CARD_H) or CARD_H
        vp = wait_viewport(hwnd, tries=CARD_VIEWPORT_TRIES)
        fixes = 0
        while vp and fixes < 4:
            if int(round(vp[0] * vp[2])) == CARD_W \
                    and int(round(vp[1] * vp[2])) == aim:
                break                      # 正好是想要的大小
            if not resize_card(hwnd, vp, want_h=aim):
                break                      # 已经一样了（或者量不出来）
            fixes += 1
            nxt = wait_viewport(hwnd, differ=vp)
            if not nxt:
                break                      # 页面不重报了，就用现在这个
            vp = nxt

        # ③ 按最新视口裁准 + 摆位（裁的是"视口那一块"，不是估算值）
        clip_card(hwnd, vp)
        log("补全小窗已裁成卡片大小（%s）"
            % (f"按页面报的视口 {vp[0]}×{vp[1]}，改了 {fixes} 次" if vp
               else "页面没报视口，按估算，可能差几像素"))

        # ④ 兜底核对：样式要是被 Chromium 改回去了、或者没裁上，再来一次。
        if not is_frameless(hwnd) or not card_is_placed(hwnd):
            clip_card(hwnd, vp)

        # ⑤ 露脸（正常它自己就显示了；不显示说明哪里压着它）+ 再还一次焦点。
        if not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            log("补全小窗自己没显示出来，手动显了一下")
        self._give_back_focus(hwnd)

        # ⑥ 内容比窗口矮就收矮（2026-11-07 凌晨）。
        #    ★ 放在最后，是因为它要等页面把 /api/fill 拿回来才报得出来 ——
        #      先露脸、先还焦点，别让"等页面"耽误前面那两件事。
        self._sync_card(hwnd, vp, wait=1.2)

    def _sync_card(self, hwnd, vp=None, wait: float = 0.0):
        """把窗口高矮对到页面说的那样 —— 高了收矮，矮了长回去。

        ★ 用户原话（2026-11-07 01:01）：「下面不要留这么一大片空白」。
          截图里那张卡是"这一天已经没有空档要补了"，上面四行字，下面 270 像素
          全是照片背景。窗口本来是给"要填空档"那张卡定的 430×400，收尾卡用不着。
        ★ 2026-11-07 01:20 改成**双向**（第五十九层）。原来只收不放，理由是
          "正常补全那张卡永远占满，中途改高矮会让他在打字时跳一下"。这话只对
          一半：收尾那两张卡（127 / 153）都比满高矮，一旦开窗时按 128 开
          而页面这边其实是 153 的"都过了一遍"，只收不放就是**内容被裁掉**、
          而且没有任何提示。现在有页面明确的两种说法（`·full` / `·fitNNN`），
          该长回去就长回去 —— 打字时那张卡是 `.fillcard`，报的是 `·full`，
          本来就不在这条路上，不会边打字边跳。
        ★ 反过来，预判对了就一步不动：差值 8 像素以内直接返回，`SetWindowPos`
          每调一次系统都会重播一遍窗口动画，那本身就是一次闪。
        ★ 等页面报数最多 `wait` 秒（收尾卡是 fetch 回来才画的）；平时
          `_watch_card` 每半秒也调一次这里，所以"补完最后一段"那张卡也会变。
        """
        if not hwnd:
            return vp
        want = 0
        deadline = time.time() + max(0.0, wait)
        while True:
            want = CARD_H if card_wants_full(hwnd) else card_want_h(hwnd)
            if want or time.time() >= deadline:
                break
            time.sleep(0.02)
        if not want:
            return vp                    # 页面还没画完，别猜
        if vp is None:
            vp = card_viewport(hwnd)
        if not vp:
            return vp
        cur = int(round(vp[1] * vp[2]))
        want = max(CARD_MIN_H, min(CARD_H, want))
        if abs(cur - want) <= 8:
            return vp                    # 已经差不多，别为了几像素再动一次
        if not resize_card(hwnd, vp, want_h=want):
            return vp
        nxt = wait_viewport(hwnd, differ=vp)
        clip_card(hwnd, nxt or vp)
        if want < cur:
            log(f"补全小窗收成内容那么高（{cur} → {want}）")
        else:
            log(f"补全小窗长回满高（{cur} → {want}）")
        return nxt or vp

    def _give_back_focus(self, hwnd) -> None:
        """小窗要是把前台抢走了，把焦点还给原来那个窗口。

        ★ 实测（2026-11-06 晚，`logs/_pos_probe.py`）：**带不带 SW_HIDE 它都抢** ——
          两种开法都是 800 多毫秒时"它是前台=True"。隐身只能让这次抢夺看不见，
          挡不住；他正在打的字照样会断。所以隐身那一步去掉了（见 `open_fill_card`），
          这里必须真的还回去。
        ★ 还回去靠 `force_foreground`（AttachThreadInput），不是裸 SetForegroundWindow：
          后台进程没资格改前台，裸调一般悄悄失败。
        ★ 还失败了也不是死局：`_watch_card` 30 分钟后会自己把卡收掉。
        """
        prev = getattr(self, "_card_prev_fg", 0)
        if not prev or prev == hwnd:
            return
        if user32.GetForegroundWindow() != hwnd:
            return                      # 没抢走，不用管
        if force_foreground(prev):
            log("小窗抢了前台，已还回去")
        else:
            log("小窗抢了前台，没能还回去（前台锁）")

    def _take_card(self) -> str:
        """问服务端「有没有要开的补全小窗」。有就取走 —— 一次点击只开一个。"""
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.request("GET", "/api/fill/card")
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
            if resp.status != 200:
                return ""
            return str(json.loads(raw.decode("utf-8")).get("date") or "")
        except Exception:
            return ""          # 服务还没起来 / 正在重启：下一轮再问

    def card_guard(self) -> None:
        """每 1.5 秒取一次件：页面点了「开始补全」，这里负责把窗开出来。

        ★ 为什么是轮询、不是让页面直接叫：页面在浏览器里，开不了本机进程；
          服务端也没法反过来叫我们。1.5 秒问一次、一次几十字节，
          比在服务端塞一套"通知托盘"的机制简单得多，而且两边随便重启都不会
          留下半截状态。
        """
        time.sleep(3)              # 开机那阵先把界面服务让出来
        while True:
            try:
                date = self._take_card()
                if date:
                    if self.open_fill_card(date):
                        log(f"按页面的意思开了补全小窗（{date}）")
                    else:
                        # 开不出来：退回老路，至少让界面把卡画出来 ——
                        # 不能"点了开始补全，屏幕上什么都没发生"。
                        self._post_pending(date)
                        self.open_ui(fill=date)
                        log(f"补全小窗开不出来，退回界面内嵌（{date}）")
            except Exception as e:   # 这条线程死了就再也没人开小窗了
                log(f"补全小窗取件出错：{e}")
            time.sleep(CARD_POLL_SEC)

    # ── 补全提醒：到点了把界面端到眼前（2026-11-05） ──────────────
    #
    # 用户原话：「昨天晚上11:30的时候并没有右下角提醒，今天起床打开电脑后
    # 也没有提醒」。查下来提醒本身没坏，坏在**它住在页面里**：
    # 网页右下角那块提示条要靠页面里的脚本画出来，而页面只在他点托盘图标时
    # 才存在。那天晚上他在全屏玩单机游戏，第二天开机只拉起托盘 —— 两次都没有页面，
    # 于是两次都"没提醒"。
    #
    # 所以他选的做法是：到点时如果界面没开着，程序自己把它打开。
    # 托盘是常驻的，只有它能做这件事。
    #
    # ★ 判"该不该提醒"仍然只问服务端（ui/fill.py 算的 due / missed）。
    #   不在这里按 config 再判一遍钟点：空档和"到点"的口径只能有一处，
    #   两份实现迟早会一天说"该弹"、另一天说"不该"（这个项目为两套规则
    #   栽过三次，见 docs/交接单.md 坑 141）。
    # ★ 一天只端一次（logs/.fill-opened）。不然每 60 秒都来提窗口，
    #   他手动切走又会被拽回来，那比不提醒更烦。

    def _fill_status(self, date: str):
        """问本机服务端：这一天该不该提醒、还欠几段。连不上就返回 None。"""
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.request("GET", f"/api/fill?date={date}")
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            if resp.status != 200:
                return None
            return json.loads(body.decode("utf-8"))
        except Exception:
            return None

    def _english_status(self, date: str):
        """问本机服务端：今天有没有英文要改、到没到晚上那个钟点（2026-12-17）。
        连不上就返回 None —— 和 _fill_status 一个规矩。"""
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.request("GET", f"/api/english/remind?date={date}")
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            if resp.status != 200:
                return None
            return json.loads(body.decode("utf-8"))
        except Exception:
            return None

    def _marks(self, path: str) -> set:
        try:
            with open(path, encoding="utf-8") as f:
                return {x.strip() for x in f if x.strip()}
        except OSError:
            return set()

    def _mark(self, path: str, key: str) -> None:
        marks = self._marks(path)
        marks.add(key)
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            # 只留最近 12 条（key 以日期开头，sorted 就是时间序），
            # 这文件一天最多多一行，不清理也不会长大，但没必要留一年
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(sorted(marks)[-12:]) + "\n")
        except OSError:
            pass

    def _fill_marks(self) -> set:
        return self._marks(FILL_MARK)

    def _fill_mark(self, key: str) -> None:
        self._mark(FILL_MARK, key)

    def _remind_once(self, key: str, why: str,
                     title: str = "", text: str = "",
                     fill_date: str = "") -> bool:
        """提醒他一次；今天已经提醒过就什么都不做。

        ★ 2026-11-05 深夜改的（用户第三十四轮）。原话：
          「我不主动打开这个界面，我在电脑上干别的事情的时候，
            在整个电脑屏幕上的右下角有弹窗，不是这个界面的右下角弹窗」。
          当时做成了「先弹系统通知，点一下再去补」。
        ★★ 2026-11-06 晚又改回来了（用户第四十一轮）。原话：
          「不要（那条通知），直接出现（补全小窗）」——
          那张通知本来就是"多余的中间人"：它自己也要占一眼右下角，
          点它出来的还是同一张小窗，等于把一步拆成两步。
          现在**先去开小窗**；开不出来（没装 Edge / 关了应用模式）才退回
          系统通知 + 打开界面 —— 宁可吵一点，不能静默失败。
        """
        if key in self._fill_marks():
            return False
        if not port_open(self.port):
            return False           # 服务还没起来，打开也只是白屏
        # ★ 屏幕上只能有一张卡（2026-11-06 晚）：一轮可能同时欠"昨天"和"今天"，
        #   两件事都开卡的话，第二张会把第一张关掉 —— 他看见的是屏幕上闪两张窗，
        #   最后只剩后半件。所以先等这一张收掉，下一分钟再说下一件。
        #   不写标记，等于是"延后"，不是"放过"。
        if self._card_busy():
            if self._card_wait_key != key:
                self._card_wait_key = key
                log(f"{why}：已经有一张补全小窗开着，等它收掉再提醒")
            return False
        self._card_wait_key = ""
        date = fill_date or self._pick_fill_date()
        if date and self.remind_fill(date, fallback=False, quiet=True):
            log(f"{why}：直接在屏幕右下角开了补全小窗（{date}）")
            self._fill_mark(key)
            return True
        # 小窗开不出来：发通知（他还能点），再照老路打开界面
        sent = False
        if callable(self.notifier) and title:
            try:
                sent = bool(self.notifier(title, text, date))
            except Exception as e:     # 通知出岔子不许把这条提醒线带死
                log(f"弹系统通知出错：{e}")
                sent = False
        if sent:
            log(f"{why}：小窗开不出来，已弹系统通知")
        else:
            name = self.cfg.get("app_name", "时间日记")
            hwnd = find_ui_window(name)
            if hwnd:
                log(f"{why}：通知也发不出去，已把界面提到前面")
            else:
                log(f"{why}：通知也发不出去，改为打开界面")
        # ★ 这条路也要落到"补哪一天"（2026-11-06）：通知发不出去时
        #   直接把他送到页面，那就更得把页面送到那一段上 ——
        #   否则成了"打不开通知的程序还顺便把他扔在首页"。
        self.remind_fill(date)
        self._fill_mark(key)
        return True

    def _fill_round(self) -> list:
        """这一轮有哪几件事要提醒。返回 [(key, why, 标题, 正文), ...]。

        顺序是"先昨天、再今天"：昨天欠的是旧账，先提；补完或者按了
        「昨天的不补了」，今天的到点提醒才有意义。
        ★ 通知里要写清楚「欠几段」，不然他只看到"还有几段没补"，
          不知道是两段还是十段，就懒得点开。
        """
        out = []
        now = datetime.now()
        # ★ 2026-11-07：今天从 day_start 算起。凌晨 00:40 还在"昨天"这一天里，
        #   所以不能到零点就把"今天"翻过去 —— 那正是用户说的那件事。
        today = dayclock.today(self.cfg, now)
        yest = dayclock.shift(today, -1)
        st = self._fill_status(yest)
        if st and st.get("missed"):
            n = len(st.get("gaps") or [])
            out.append((f"{today}/missed", "昨天还有几段没补",
                        "昨天还有几段没记上",
                        f"{n} 段空着，点这里打开补一下" if n else "点这里打开补一下",
                        yest))
        st = self._fill_status(today)
        if st and st.get("due"):
            n = len(st.get("gaps") or [])
            out.append((f"{today}/due", f"到点了（{st.get('remind', '')}）",
                        "该补一下今天了",
                        f"今天还有 {n} 段没记上" if n else "点这里打开补一下",
                        today))
        return out

    def _maybe_remind(self, todo: list) -> None:
        """要提醒时：能弹就弹，不能弹（全屏游戏/演示）就先压着。

        ★ 压着的时候**不写 .fill-opened 标记**（见 can_notify 的说明）：
          写了就等于"今天已经提醒过了"，他从游戏里出来再也等不到那一条。
        ★ 压着的这段时间不等"下一分钟的轮询"：盯着那个全屏进程，
          它一关就立刻重查一遍（`_hold_until_exit`）。
        """
        if not todo:
            self._stop_hold()           # 没有债要还了，不用再盯着谁
            return
        if not can_notify():
            # ★ 只有"全屏程序占着屏幕"才有进程可等；锁屏 / 免打扰 / 演示模式
            #   没有对应的进程，那几种仍然靠每分钟重试。
            #   这里再问一次状态，是为了分清是哪一种（can_notify 只回答能不能弹）。
            if notify_state() in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN):
                pid = foreground_pid()
                if pid and pid != os.getpid():
                    self._hold_until_exit(pid)
            if todo[0][0] != self._busy_key:
                self._busy_key = todo[0][0]
                log("现在全屏/忙，提醒先压着，等那个程序关掉再弹")
            return
        self._busy_key = ""
        self._stop_hold()
        for item in todo:
            key, why, title, text = item[:4]
            fill_date = item[4] if len(item) > 4 else ""
            self._remind_once(key, why, title, text, fill_date)

    # ── 晚上那条「有英文要改一下」的通知（2026-12-17） ────────────────
    #
    # 用户原话（2026-12-17）：「每天如果有英文进程晚上不会主动让我打开改，
    #   有英文进程或者日记中有英文都应该让我改」。他定的三条：
    #   · 时间：跟补全提醒同一个钟点（fill_time，默认 23:30）；
    #   · 「日记里有英文」按日记正文里出现英文单词算；
    #   · 先弹右下角系统通知，点一下才打开界面并亮出英文名卡。
    #
    # 和补全那条分开写、不塞进 _fill_round：
    #   · 补全提醒要「今天还有空档」才 due；这里只要到点就得查 —— 今天要是一点
    #     空档都没有，英文名照样得问；
    #   · 补全的小窗是补空档专用的（mini=1 只有那一张卡），英文名卡长在主界面上，
    #     开法不一样（见 open_english）。
    # 两条在同一个 fill_guard 循环里、用同一个钟点，所以是一起到点的。

    def _english_text(self, st: dict):
        """把服务端那份状态写成通知的 (标题, 正文, 该打开哪天)。"""
        nm = st.get("names") or {}
        dy = st.get("diary") or {}
        n = int(nm.get("count") or 0)
        nl = [str(x) for x in (nm.get("names") or []) if x]
        dl = [str(x) for x in (dy.get("words") or []) if x]
        dday = str(dy.get("date") or "")
        today = str(st.get("date") or "")

        def short(items, k=3):
            head = "、".join(items[:k])
            return head + ("…" if len(items) > k else "")

        if n:
            title = f"今天还有 {n} 个英文名没改"
            if dl:
                text = (f"{short(nl)}。另外 {dday} 的日记里也有英文：{short(dl)}。"
                        f"点这里改成中文")
            else:
                text = f"{short(nl)}，点这里改成中文"
            return title, text, today
        title = "日记里有英文"
        text = f"{dday} 的日记里有 {short(dl)}，点这里打开那一天看看"
        return title, text, dday

    def _maybe_remind_english(self) -> bool:
        """到点了（fill_time）看一眼：今天有英文程序名没改 / 日记里有英文 → 弹一条通知。

        一天只弹一次（ENGLISH_MARK 记 `<日期>/english`）。
        全屏游戏占着屏幕时先压着，下一分钟再试（能不能弹由系统的 can_notify 说了算）。
        通知发不出去就直接开界面去改 —— 宁可吵一点，不要静默失败。
        """
        today = dayclock.today(self.cfg, datetime.now())
        key = f"{today}/english"
        if key in self._marks(ENGLISH_MARK):
            return False
        if not port_open(self.port):
            return False                  # 服务还没起来，问了也是白问
        st = self._english_status(today)
        if not st or not st.get("ready") or not st.get("any"):
            return False
        if not can_notify():
            return False                  # 全屏 / 忙：下一分钟再看
        title, text, date = self._english_text(st)
        sent = False
        if callable(self.notifier):
            self._notify_kind = "english"
            try:
                sent = bool(self.notifier(title, text, date))
            except Exception as e:      # 通知出岔子不许把这条提醒线带死
                log(f"弹英文提醒通知出错：{e}")
                sent = False
            finally:
                self._notify_kind = "fill"
        if sent:
            log(f"英文提醒：{title}（{date}）已弹通知")
        else:
            log(f"英文提醒：{title}（{date}），通知没发出去，直接打开界面")
            self.open_english(date)
        self._mark(ENGLISH_MARK, key)
        return True

    def _stop_hold(self) -> None:
        """不再盯着谁了（提醒已经弹出去 / 没有债了）。"""
        if self._hold_stop is not None:
            self._hold_stop.set()
        self._hold_pid = 0
        self._hold_stop = None

    def _hold_until_exit(self, pid: int) -> None:
        """盯着这个 pid，它一关就把提醒循环叫醒。

        ★ 一个 pid 只盯一次：每 60 秒重进 `_maybe_remind` 时不许又起一个线程。
        ★ 换了新的程序挡屏幕（关游戏又全屏看电影）就改盯新的，旧的叫停。
        """
        if pid == self._hold_pid:
            return
        if self._hold_stop is not None:
            self._hold_stop.set()
        self._hold_pid = pid
        stop = threading.Event()
        self._hold_stop = stop

        def watch():
            gone = wait_process_exit(pid, stop)
            if gone and self._hold_pid == pid:
                log(f"挡着提醒的那个程序（pid {pid}）关掉了，立刻再看一眼")
                self._hold_wake.set()

        threading.Thread(target=watch, name="fill-hold", daemon=True).start()

    def _wait_server(self, limit: float = 60.0) -> bool:
        """开机后第一轮别死等：界面服务一就绪就立刻查。

        ★ 用户 2026-11-06 的原话是「开机后立刻在右下角出现提示」。
          原来这里写死 `sleep(45)`，理由是"开机那阵子系统还在起"——
          可服务其实 2 秒就起来了，剩下 43 秒全是白等。
          现在改成盯着端口，起来就走；真起不来也最多等 60 秒，之后照常每分钟重试。
        """
        t0 = time.time()
        while time.time() - t0 < limit:
            if port_open(self.port):
                return True
            time.sleep(1)
        return False

    def fill_guard(self) -> None:
        """每分钟看一眼：昨天还欠账、或者今天到点了，就在右下角弹一条通知。

        他能看见的前提是"不在全屏游戏里"——那是系统说了算，见 can_notify()。
        """
        if not self._wait_server():
            log("等界面服务超过 60 秒，提醒改成一分钟一次地重试")
        while True:
            try:
                cfg = load_config()        # 每分钟重读：改了开关/钟点不用重启托盘
                self.cfg.update(cfg)
                if cfg.get("fill_enabled", True):
                    self._maybe_remind(self._fill_round())
                # 英文提醒（2026-12-17）：同一个钟点（fill_time）看今天有没有
                # 英文程序名 / 日记里的英文；和 fill_enabled 无关，单独一条线。
                self._maybe_remind_english()
            except Exception as e:     # 这条线程死了就再也没人提醒了，绝不许它退出
                log(f"补全提醒检查出错：{e}")
            # 被 _hold_until_exit 叫醒（全屏游戏关掉了）就立刻重查，不再等满 60 秒
            self._hold_wake.wait(60)
            self._hold_wake.clear()


class Tray:
    def __init__(self, cfg: dict, rt: Runtime):
        self.cfg = cfg
        self.rt = rt
        self.hwnd = None
        self.hicon = None
        self._proc = WNDPROC(self._wndproc)   # 必须留引用，否则会被 GC 掉
        self.class_name = "TimeDiaryTrayWnd"
        self.error = None
        self._cfg_mtime = 0.0      # 配置文件的修改时间，用来发现"软件名被改了"
        # 资源管理器重启后会广播这个消息，收到就把图标重新挂回去
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        # 右下角那张自绘提示卡片（系统通知被关掉时的备用通道，见 _deliver）
        # 提示卡片计时用的三样：窗口句柄、文字、出现的时刻
        self._popup = None
        self._popup_text = ("", "")
        self._popup_at = 0.0     # 卡片是什么时候画出来的（time.time），兜底销毁用
        self._popup_proc = WNDPROC(self._popup_wndproc)
        # 最近一条提醒是关于哪一天的：点通知 / 点卡片时拿它去补那一天、改那天英文名
        self._notify_date = ""
        # 最近一条提醒是哪种：「fill」补全 / 「english」英文名与日记里的英文（见 _deliver）
        self._notify_kind = "fill"

    # ── 窗口过程 ──
    def _wndproc(self, hwnd, msg, wparam, lparam):
        """窗口过程。外面这层 try 是保命的 —— 2026-11-06 深夜加的。

        ★ 为什么必须有：这个函数是被 ctypes 以回调形式交给 Windows 的，
          里面一旦抛异常，异常不会冒到任何地方 —— 托盘是 pythonw 启动的，
          stderr 是 None，连 traceback 都打不出来。结果就是：
          **点菜单没反应、日志一行没有、图标还好好地在托盘里**。
          「试一下提醒」（现在叫「补全空余时间」）就这么静默失效过一次
          写漏了 `rt.`，AttributeError），查了半天。
        ★ 所以这里把异常吃下来、写盘，宁可留下一行"出错"的日志，
          也不要让下次再看见"没反应"三个字。
        """
        try:
            return self._on_message(hwnd, msg, wparam, lparam)
        except Exception:
            log("托盘窗口过程出错（这一下点击/这次刷新没生效）：\n"
                + traceback.format_exc())
            return 0

    def _on_message(self, hwnd, msg, wparam, lparam):
        if self.taskbar_created and msg == self.taskbar_created:
            log("资源管理器重启过，重新挂托盘图标")
            self._add_icon(hwnd)
            return 0
        if msg == WM_SHOW_POPUP:
            # 别的线程只能投消息，窗口必须在这个线程建（它属于创建它的线程）
            self._show_popup()
            return 0
        if msg == WM_TRAY:
            low = lparam & 0xFFFF
            # 他点了右下角那条系统通知：这才是"他自己要打开"，不是我们替他打开
            if low == NIN_BALLOONUSERCLICK:
                if self._notify_kind == "english":
                    log("用户点了英文提醒通知，去改英文")
                    self.rt.open_english(self._notify_date)
                else:
                    log("用户点了补全通知，去补那一天")
                    self.rt.remind_fill(self._notify_date)
                return 0
            if low in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.rt.open_ui()
                return 0
            if low in (WM_RBUTTONUP, 0x007B):   # 0x007B = WM_CONTEXTMENU
                self._show_menu(hwnd)
                return 0
            return 0
        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == ID_OPEN:
                self.rt.open_ui()
            elif cmd == ID_TEST_NOTIFY:
                # 只弹一次，不写 .fill-opened（那是给真提醒用的，不能被测试占掉）
                # ★ 2026-11-06 晚第四十一轮：试弹也走真提醒那条路 —— 直接出卡。
                #   不然"试一下"演的和真到点做的不是同一件事，等于验了个假的。
                #   没有欠账时拿今天顶替，至少让他看见卡片长什么样。
                # ★★ 2026-11-06 深夜修（用户：「现在点试一下提醒没反应」）：
                #   这两行以前写成 `self._pick_fill_date()` / `self.remind_fill()`
                #   —— 那两个方法在 **Runtime** 上，Tray 上没有。点下去当场
                #   AttributeError；而这行代码跑在 ctypes 回调里、托盘又是
                #   pythonw 启动的（stderr 是 None），异常被系统悄悄吞掉：
                #   屏幕没反应、日志一行没有、图标照样在。查了半天才发现。
                date = self.rt._pick_fill_date() or dayclock.today(self.cfg)
                ok = self.rt.remind_fill(date, fallback=False)
                if not ok:
                    # 卡开不出来才发通知（正常情况下他根本看不见这一条）
                    ok = self._deliver("时间日记 · 补全空余时间",
                                       "点这里补上没记的那几段", date)
                log(f"托盘菜单「补全空余时间」-> {ok}（{date}）")
            elif cmd == ID_FOLDER:
                os.startfile(os.path.join(ROOT, self.cfg.get("data_dir", "data")))
            elif cmd == ID_LOG:
                os.startfile(LOG_DIR)
            elif cmd == ID_AUTOSTART:
                set_autostart(not autostart_enabled())
            elif cmd == ID_RELOAD:
                log("用户从托盘菜单重载采集器")
                threading.Thread(target=self.rt.reload_recorder, args=("tray",),
                                 daemon=True).start()
            elif cmd == ID_EXIT:
                log("用户从托盘退出")
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_TIMER and wparam == TIMER_HEALTH:
            self.rt.poll_signals()
            self._sync_name(hwnd)
            self._sweep_popup()      # ★ 卡片超过寿数就强制收掉，绝不许常驻
            self.rt.health()
            return 0
        if msg == WM_QUERYENDSESSION:
            # 关机 / 注销：趁还来得及，把数据写完
            log("系统要关机了，收尾保存")
            self.rt.stop()
            return 1
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._remove_icon(hwnd)
            user32.KillTimer(hwnd, TIMER_HEALTH)
            self._drop_popup()       # 托盘退了，卡片不许留在屏幕上
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _sync_name(self, hwnd) -> None:
        """软件名在设置页可以随时改，这里跟着变，不用重启。

        平时只做一次 stat；只有配置文件真被写过（mtime 变了）才重读。
        """
        try:
            mtime = os.path.getmtime(CONFIG_PATH)
        except OSError:
            return
        if mtime == self._cfg_mtime:
            return
        self._cfg_mtime = mtime
        try:
            cfg = load_config()
        except (OSError, ValueError):
            return
        name = (cfg.get("app_name") or "时间日记").strip() or "时间日记"
        if name == self.cfg.get("app_name"):
            return
        self.cfg["app_name"] = name
        self.rt.cfg["app_name"] = name
        user32.SetWindowTextW(hwnd, name)
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = f"{name} · 正在记录"[:120]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        log(f"软件名已改成「{name}」")

    def _show_menu(self, hwnd) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "打开界面")
        # 验"到点提醒到底会不会弹"用这一项：不用等到 23:30，也不用改设置
        # 名字说人话（2026-11-06 深夜，用户：叫「补全空余时间」）——
        # 「试一下提醒」听着像在测一个叫"提醒"的零件，他要的是补那几段空档。
        user32.AppendMenuW(menu, MF_STRING, ID_TEST_NOTIFY, "补全空余时间")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_FOLDER, "打开数据文件夹")
        user32.AppendMenuW(menu, MF_STRING, ID_LOG, "打开日志")
        user32.AppendMenuW(menu, MF_STRING, ID_RELOAD, "重载记录规则")
        flag = MF_STRING | (MF_CHECKED if autostart_enabled() else 0)
        user32.AppendMenuW(menu, flag, ID_AUTOSTART, "开机自启")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "退出")

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        # TrackPopupMenu 的经典坑：不先抢前台，点别处菜单不会消失
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_LEFTALIGN | TPM_BOTTOMALIGN,
                              pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)

    def balloon(self, title: str, text: str) -> bool:
        """在**屏幕**右下角弹一条系统通知（托盘气泡）。返回"交给系统了没有"。

        为什么是托盘气泡而不是真正的 Toast（2026-11-05 查过）：
          · 桌面程序直接调 Windows.UI.Notifications 发 toast，必须先注册一个
            AppUserModelID + 开始菜单快捷方式；没注册时调用成功、屏幕上
            什么都不出来 —— 典型的静默失败。
          · PyPI 上的 windows-toasts / winotify 绕不开这一步（有的靠临时
            注册，有的靠 PowerShell），还得为"发一条通知"多装一个包；
            而这个项目的约定是「Python 装好就能跑」（见 diary.py 开头）。
          · Shell_NotifyIcon + NIF_INFO 零依赖，Win10 会把它画成右下角横幅
            并留在通知中心，Win11 是临时横幅（不留在中心）。对"到点了提醒
            一下、点开去补"这个场景正好。
        ★ 一个绕不过去的前提：系统「设置 → 通知」是开着的。关掉之后这个调用
          仍然返回成功，但屏幕上什么都没有 —— 所以调用方不能只信返回值，
          这也正是 _remind_once 保留"退回打开界面"那条路的原因。
        """
        if not self.hwnd or not self.hicon:
            return False
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_INFO | NIF_ICON | NIF_TIP
        nid.hIcon = self.hicon
        nid.szTip = (f"{self.cfg.get('app_name', '时间日记')} · 正在记录")[:120]
        # szInfoTitle 64 个字符、szInfo 256 个（都含结尾的 \0）
        nid.szInfoTitle = (title or self.cfg.get("app_name", "时间日记"))[:63]
        nid.szInfo = (text or "")[:255]
        nid.dwInfoFlags = NIIF_INFO
        ok = bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
        if not ok:
            log(f"弹通知失败：Shell_NotifyIcon(NIM_MODIFY) 返回 0"
                f"，err={ctypes.get_last_error()}")
        return ok

    # ── 自绘提示卡片：系统通知走不通时的备用通道 ───────────────────
    #
    # 2026-11-05 深夜实测的三件事，缺一条都不会走到这里：
    #   ① 这台机器 `ToastEnabled = 0` —— 系统通知全局关着，托盘气泡画不出来；
    #   ② 用户在全屏玩游戏时，普通 topmost 窗口也被游戏挡住（两次截图都是纯游戏画面）；
    #   ③ `SHQueryUserNotificationState` 那时候返回 2（BUSY）—— 系统在说"别打扰"。
    # 所以：通知能弹就弹；不能弹就自己画一张卡片贴在屏幕右下角，
    # 九秒后自己消失，点它打开界面。

    def _popup_wndproc(self, hwnd, msg, wparam, lparam):
        """自绘提示卡片的窗口过程。同样要接住异常（理由见 `_wndproc`）。"""
        try:
            return self._on_popup_message(hwnd, msg, wparam, lparam)
        except Exception:
            log("提示卡片窗口过程出错：\n" + traceback.format_exc())
            return 0

    def _on_popup_message(self, hwnd, msg, wparam, lparam):
        if msg == 0x000F:                      # WM_PAINT
            ps = PAINTSTRUCT()
            dc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            r = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(r))
            bg = gdi32.CreateSolidBrush(0x33233A)      # COLORREF 是 BGR
            user32.FillRect(dc, ctypes.byref(r), bg)
            gdi32.DeleteObject(bg)
            title, text = self._popup_text
            gdi32.SetBkMode(dc, 1)                     # TRANSPARENT
            f1 = gdi32.CreateFontW(-17, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0,
                                   "Microsoft YaHei UI")
            old = gdi32.SelectObject(dc, f1)
            gdi32.SetTextColor(dc, 0xF2ECF6)
            t1 = wt.RECT(18, 14, r.right - 16, 44)
            user32.DrawTextW(dc, title, -1, ctypes.byref(t1),
                             0x0020 | 0x0800 | 0x0100)   # 单行|不走 & 助记符|尾部省略
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(f1)
            f2 = gdi32.CreateFontW(-14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                                   "Microsoft YaHei UI")
            old2 = gdi32.SelectObject(dc, f2)
            gdi32.SetTextColor(dc, 0xC9BFD4)
            t2 = wt.RECT(18, 44, r.right - 16, r.bottom - 10)
            user32.DrawTextW(dc, text, -1, ctypes.byref(t2),
                             0x0010 | 0x0800)            # 折行|不走 & 助记符
            gdi32.SelectObject(dc, old2)
            gdi32.DeleteObject(f2)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if msg == WM_LBUTTONUP:
            # 他自己点这张卡片：这才算"他要打开"，不是我们替他打开
            self._drop_popup()
            if self._notify_kind == "english":
                self.rt.open_english(self._notify_date)
            else:
                self.rt.remind_fill(self._notify_date)
            return 0
        if msg == WM_TIMER and wparam == TIMER_POPUP:
            user32.KillTimer(hwnd, TIMER_POPUP)
            self._drop_popup()
            return 0
        if msg == WM_DESTROY:
            if self._popup == hwnd:
                self._popup = None
            # ★ 这里绝不能 PostQuitMessage：这是副窗口，托盘的 GetMessage 还在用
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _drop_popup(self) -> None:
        """把卡片收掉。无论从哪条路来（到时间、被点、托盘退出、兜底），都走这里。

        ★ 只在真有卡片的时候才建窗口、才占屏幕右下角那一块；
          没通知的时候这里是个空操作 —— 屏幕上不该有我们的窗口。
        """
        hwnd = self._popup
        self._popup = None
        self._popup_at = 0.0
        if hwnd and user32.IsWindow(hwnd):
            user32.KillTimer(hwnd, TIMER_POPUP)
            user32.DestroyWindow(hwnd)

    def _sweep_popup(self) -> None:
        """健康检查顺手看一眼卡片：超过 POPUP_MAX_S 还没走，就强制收掉。

        为什么要有这一道：卡片靠 SetTimer 自己收，而定时器消息万一没送到
        （窗口卡住、SetTimer 返回 0），它就会一直盖在屏幕右下角 ——
        用户看到的是"右下角被程序占了"，而且挡住他正在用的程序的点击。
        """
        if not self._popup:
            return
        if not user32.IsWindow(self._popup):
            self._popup = None
            self._popup_at = 0.0
            return
        if time.time() - self._popup_at >= POPUP_MAX_S:
            log("提示卡片超时没收，强制收掉")
            self._drop_popup()

    def _show_popup(self) -> None:
        """真的把卡片画出来。**必须在消息循环那个线程**（WM_SHOW_POPUP 里调）。"""
        title, text = self._popup_text
        self._drop_popup()           # 上一张还在就先收掉，屏幕上最多一张
        # 摆在"可用桌面"的右下角：任务栏不算在内，免得压住开始菜单和托盘图标
        work = work_area()
        w, h = 400, 104
        x, y = work.right - w - 24, work.bottom - h - 16
        hinst = kernel32.GetModuleHandleW(None)
        hwnd = user32.CreateWindowExW(
            0x8 | 0x80 | 0x08000000 | 0x80000,   # TOPMOST|TOOLWINDOW|NOACTIVATE|LAYERED
            POPUP_CLASS, "时间日记", 0x80000000,  # WS_POPUP
            x, y, w, h, None, None, hinst, None)
        if not hwnd:
            log(f"提示卡片没建出来：err={ctypes.get_last_error()}")
            return
        rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 16, 16)
        user32.SetWindowRgn(hwnd, rgn, True)
        user32.SetLayeredWindowAttributes(hwnd, 0, 244, 0x2)   # LWA_ALPHA
        user32.ShowWindow(hwnd, 4)                              # SW_SHOWNOACTIVATE
        self._popup = hwnd
        self._popup_at = time.time()
        if not user32.SetTimer(hwnd, TIMER_POPUP, POPUP_MS, None):
            # 定时器没设上就没人收了 —— 直接交给健康检查兜底（最多多待 10 秒）
            log("提示卡片的定时器没设上，改由健康检查收尾")

    def popup(self, title: str, text: str) -> bool:
        """从任何线程喊一声"弹卡片"。窗口只能在主线程建，所以这里只投消息。"""
        if not self.hwnd:
            return False
        self._popup_text = (title or "", text or "")
        return bool(user32.PostMessageW(self.hwnd, WM_SHOW_POPUP, 0, 0))

    def _deliver(self, title: str, text: str, fill_date: str = "") -> bool:
        """提醒怎么送到他眼前：优先系统通知，不行就自己画。

        ★ 两个都要"能不能"的判断，缺一个就会出现"调用了、屏幕上没有"：
          · toast_enabled()  —— 系统通知总开关（这台机器是关的）
          · can_notify()     —— 此刻有没有全屏程序占着屏幕
        ★ fill_date 记在这儿，是为了他点通知时知道该补哪一天（remind_fill）：
          通知和点击之间隔了几秒甚至几分钟，那时候再问服务端"欠不欠"，
          可能已经被他自己补完了 —— 点哪条就补哪条才对得上。
        """
        # 这条通知是补全还是英文提醒（Runtime 弹之前会先把 _notify_kind 设好）：
        # 他点的时候要按这个分头去开补全小窗 / 英文名卡。
        self._notify_kind = getattr(self.rt, "_notify_kind", "fill")
        if fill_date:
            self._notify_date = fill_date
        else:
            # 没带日期（试弹）就把上一次的擦掉：留着的话，点「试一下」
            # 会补到上一条真提醒那一天，日期是错的还看不出来。
            self._notify_date = ""
        if toast_enabled() and can_notify():
            if self.balloon(title, text):
                return True
        return self.popup(title, text)

    def _remove_icon(self, hwnd) -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _add_icon(self, hwnd) -> bool:
        if not self.hicon:
            if os.path.isfile(ICON_PATH):
                self.hicon = user32.LoadImageW(None, ICON_PATH, IMAGE_ICON, 0, 0,
                                               LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if not self.hicon:
                self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))
                log("图标文件没加载成功，先用系统默认图标")

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = f"{self.cfg.get('app_name', '时间日记')} · 正在记录"[:120]
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            self.error = "Shell_NotifyIcon 失败，图标没挂上去"
            return False
        return True

    def create(self) -> bool:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._proc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = 0
        wc.hCursor = 0
        wc.hbrBackground = 0
        wc.lpszMenuName = None
        wc.lpszClassName = self.class_name
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:  # 1410 = 类已注册，不致命
                self.error = f"RegisterClassW 失败 err={err}"
                return False

        # 提示卡片的窗口类（同一个线程、同一个实例，只注册一次）
        wc2 = WNDCLASSW()
        wc2.style = 0
        wc2.lpfnWndProc = self._popup_proc
        wc2.cbClsExtra = 0
        wc2.cbWndExtra = 0
        wc2.hInstance = hinst
        wc2.hIcon = 0
        wc2.hCursor = 0
        wc2.hbrBackground = 0
        wc2.lpszMenuName = None
        wc2.lpszClassName = POPUP_CLASS
        if not user32.RegisterClassW(ctypes.byref(wc2)):
            err = ctypes.get_last_error()
            if err != 1410:
                log(f"提示卡片的窗口类注册失败 err={err}（不影响托盘）")

        self.hwnd = user32.CreateWindowExW(
            0, self.class_name, self.cfg.get("app_name", "时间日记"), 0,
            0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            self.error = f"CreateWindowExW 失败 err={ctypes.get_last_error()}"
            return False

        if not self._add_icon(self.hwnd):
            return False

        # 托盘已经能弹通知了，把它交给提醒线程。
        # ★ 必须放在 _add_icon 成功之后：没挂上图标就弹不了气泡，
        #   而 _remind_once 要靠 notifier 存不存在来决定走哪条路。
        # ★ 给的是 _deliver（通知 / 自绘卡片二选一），不是 balloon ——
        #   这台机器的系统通知是关着的，只给 balloon 等于永远不显示。
        self.rt.notifier = self._deliver

        user32.SetTimer(self.hwnd, TIMER_HEALTH, HEALTH_INTERVAL_MS, None)
        return True

    def run(self) -> None:
        msg = wt.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0 or ret == -1:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def main() -> int:
    os.makedirs(LOG_DIR, exist_ok=True)

    # 单实例：已经有一个在跑，就只把界面调出来，别再起第二个采集器
    mutex = kernel32.CreateMutexW(None, True, "Global\\TimeDiaryTrayMutex")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        cfg = load_config()
        log("已经有一个在跑了，只把界面打开")
        rt = Runtime(cfg)
        if wait_port(rt.port, 3):
            if port_owner(rt.port) == "ours":
                rt.open_ui()
                time.sleep(1.5)
                return 0
            # 端口被别的程序占着：绝不把浏览器指向别人的网页，宁可自己接管
            log(f"[!] 端口 {rt.port} 被别的程序占着，不打开它，重新接管")
        # 端口没起来说明那个实例有问题，往下走，重新当主角
        log("但界面服务连不上，接管")

    cfg = load_config()
    log("=" * 50)
    log(f"托盘启动 v{read_version()}")

    rt = Runtime(cfg)
    rt.start()

    tray = Tray(cfg, rt)
    if not tray.create():
        log(f"托盘图标创建失败：{tray.error}")
        rt.stop()
        return 1
    log(f"托盘图标已就绪（{cfg.get('app_name', '时间日记')}）")

    # ★ 提醒线程放在托盘挂好之后（2026-11-05 深夜）：它第一件事可能就是想弹
    #   通知，而 notifier 是 tray.create() 里才接上的。起早了就会走"打开界面"
    #   那条退路 —— 那正是用户不要的行为。
    threading.Thread(target=rt.fill_guard, name="fill-guard", daemon=True).start()

    # 页面点了「开始补全」要开小窗：托盘这边得有人取件（2026-11-06）。
    # 单独一条线程，因为它是 1.5 秒一次的 HTTP，不能挂在消息循环里 ——
    # 那会把点托盘图标的响应也拖成 1.5 秒一格。
    threading.Thread(target=rt.card_guard, name="card-guard", daemon=True).start()

    try:
        tray.run()
    except KeyboardInterrupt:
        log("收到 Ctrl+C")
    finally:
        rt.stop()
        log("已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
