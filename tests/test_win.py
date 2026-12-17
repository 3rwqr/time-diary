"""测试用：开一个真窗口，标题和寿命由命令行给。

用法：
  pythonw tests/test_win.py "测试窗口" 12
  第二个参数是活多少秒后自己关掉；不给就一直开着。
"""
import sys
import tkinter as tk

title = sys.argv[1] if len(sys.argv) > 1 else "测试窗口"
life = int(sys.argv[2]) if len(sys.argv) > 2 else 0

root = tk.Tk()
root.title(title)
root.geometry("320x200+200+200")
tk.Label(root, text=title, font=("Microsoft YaHei", 16)).pack(expand=True)

if life > 0:
    root.after(life * 1000, root.destroy)

root.mainloop()
