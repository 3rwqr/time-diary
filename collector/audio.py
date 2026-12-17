"""这个程序现在是不是在出声。

只回答一个问题：**人可能在看/在听吗**。用来决定"多久没动算离开"用哪一档门槛
（默认 3 分钟 / 放宽 30 分钟），不参与记账本身。

★ 三条约束都是实测出来的，改之前先看：

1. **按 exe 完整路径比，不能按 PID 比。**
   Chromium / Electron 类程序（短视频、视频网站客户端、Chrome）是多进程的：
   前台窗口是一个进程，声音在另一个进程里。实测当时前台 videoapp.exe pid=10824，
   真正出声的是 videoapp.exe pid=16640 —— 按 PID 比永远判成"没声"。

2. **一次查询约 30 毫秒**（枚举全部音频会话，比想象中贵）。所以结果缓存 10 秒。
   不缓存的话，在"已经过了 3 分钟、还没到 30 分钟"这一段里会每 0.5 秒查一次，
   白白吃掉 6% 的 CPU。

3. **查不到就当没声。** 库没装、COM 报错、进程取不到路径 —— 一律返回 False。
   宁可少放宽（少记一点），也不要因为查不到就把离开判据整个废掉。

已知局限（用户明确说先不管）：
  · 广告/自动播放会让"有声"一直成立 → 人会走开也一直放宽
  · 音频独占输出（ASIO、WASAPI 独占）不建标准会话 → 查不到
  · 视频本身没有音轨 → 查不到
"""

import os
import time

try:
    from pycaw.pycaw import AudioUtilities
    AVAILABLE = True
except Exception:            # 没装 / 装坏了 —— 整个功能降级，不影响记账
    AudioUtilities = None
    AVAILABLE = False

ACTIVE = 1                   # IAudioSessionState：0=不活跃 1=正在放 2=已过期
CACHE_SEC = 10.0             # 同一个程序，10 秒内不重复问 COM

_cache_t = 0.0
_cache_exe = None
_cache_val = False


def _same(session_path: str, target: str) -> bool:
    """会话里的路径和目标 exe 是不是同一个程序。

    会话那边有时只能拿到文件名（权限不够读完整路径），所以退一步比文件名。
    """
    if not session_path:
        return False
    a = session_path.lower()
    b = target.lower()
    if a == b:
        return True
    # 只拿到 "videoapp.exe" 这种、没带目录的，就比文件名
    return ("\\" not in a and "/" not in a) and a == os.path.basename(b)


def playing(exe_path: str) -> bool:
    """这个 exe 现在有没有声音在放。空路径、查不到、没装库 → 一律 False。"""
    global _cache_t, _cache_exe, _cache_val

    if not AVAILABLE or not exe_path:
        return False

    now = time.monotonic()
    if exe_path == _cache_exe and now - _cache_t < CACHE_SEC:
        return _cache_val

    val = _query(exe_path)
    _cache_t, _cache_exe, _cache_val = now, exe_path, val
    return val


def _query(exe_path: str) -> bool:
    try:
        for s in AudioUtilities.GetAllSessions():
            try:
                if s.State != ACTIVE or not s.Process:
                    continue
                try:
                    p = s.Process.exe()
                except Exception:
                    p = s.Process.name()      # 权限不够时只有文件名
                if _same(p, exe_path):
                    return True
            except Exception:
                continue                          # 这一条会话读不了，跳过
    except Exception:
        return False
    return False


def describe() -> str:
    """给采集器启动日志用的一句话。"""
    if not AVAILABLE:
        return "音频检测：没装 pycaw，这个功能不启用（只在全屏时放宽）"
    return "音频检测：前台程序在出声就放宽（pycaw 已就绪）"


if __name__ == "__main__":
    # 手工验证：python -m collector.audio
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from collector.winapi import foreground_window

    hwnd, exe, title = foreground_window()
    print("前台 :", exe)
    print("标题 :", title[:50])
    t0 = time.perf_counter()
    r = _query(exe)
    print(f"在出声 = {r}   （第一次查询 {(time.perf_counter() - t0) * 1000:.1f} 毫秒）")
    print("\n正在出声的会话：")
    for s in AudioUtilities.GetAllSessions() if AVAILABLE else []:
        if s.State == ACTIVE:
            name = s.Process.name() if s.Process else "（系统）"
            print(f"  pid={s.ProcessId:<7} {name}")
