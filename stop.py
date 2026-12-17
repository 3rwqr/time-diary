"""通知正在跑的托盘进程退出（优雅收尾，会把最后一段数据写进文件）。

平时用不着它 —— 右键托盘图标 → 退出 就够了。
这个文件是给「托盘图标被折叠起来、看不见」的时候用的：
双击 停止.bat 就会调它。
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import tray  # noqa: E402


def main() -> int:
    hwnd = tray.user32.FindWindowW("TimeDiaryTrayWnd", None)
    if not hwnd:
        print("没发现正在运行的时间日记（可能本来就停了）。")
        return 1

    print("正在通知它退出…")
    tray.user32.PostMessageW(hwnd, tray.WM_COMMAND, tray.ID_EXIT, 0)

    for i in range(30):
        time.sleep(0.5)
        if not tray.user32.FindWindowW("TimeDiaryTrayWnd", None):
            print(f"已停止（用时 {i * 0.5:.1f} 秒），数据已保存。")
            return 0

    print("15 秒还没退出，可能卡住了。可以到任务管理器结束 pythonw.exe。")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
