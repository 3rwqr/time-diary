"""测试用：开一个窗口，中途最小化再恢复，看采集器怎么记。

为什么要测这个：
win32-window-monitor 的文档里有一句提示 ——
  "SYSTEM_FOREGROUND is not sent when restoring a minimized window"
也就是说「最小化再恢复」不会触发前台切换事件。
我用的是 SHOW 事件（恢复时应该会发 SHOW），理论上能覆盖，但必须实测确认，
否则用户最小化一个窗口再打开，那条记录会莫名其妙断成两条。

用法：pythonw tests/test_minimize.py "标题"
时间线：第 0 秒出现 → 第 6 秒最小化 → 第 12 秒恢复 → 第 20 秒关闭
"""
import sys
import tkinter as tk

title = sys.argv[1] if len(sys.argv) > 1 else "最小化测试"

root = tk.Tk()
root.title(title)
root.geometry("340x200+300+300")
tk.Label(root, text=title, font=("Microsoft YaHei", 14)).pack(expand=True)

root.after(6000, root.iconify)        # 第 6 秒最小化
root.after(12000, root.deiconify)     # 第 12 秒恢复
root.after(20000, root.destroy)       # 第 20 秒关闭

root.mainloop()
