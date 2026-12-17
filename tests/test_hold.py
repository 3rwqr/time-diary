# -*- coding: utf-8 -*-
"""「等挡着屏幕的那个程序关掉」的自测。

    python tests/test_hold.py

为什么单独一份：这套东西是直接跟 Windows 打交道的
（OpenProcess / WaitForSingleObject），出错方式很安静 ——
句柄被截断时它不报错，只是永远超时，于是"提醒再也没弹过"。

测什么：
  一 通知状态：5 才算能弹，2/3 是全屏
  二 进程活着 / 死了，判断得对不对
  三 等进程结束：等得到、等不到会立刻返回、能被叫停
  四 源码约定：被压着时盯的是那个进程，而不是每分钟硬等
"""
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tray   # noqa: E402

OK = 0


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}")
        if detail:
            print(f"     {detail}")
        raise SystemExit(f"挂了：{name}")


def spawn(seconds: float):
    """起一个只会睡觉的子进程，当"游戏"用。"""
    return subprocess.Popen([sys.executable, "-c",
                             f"import time; time.sleep({seconds})"])


print("一、通知状态")
st = tray.notify_state()
ck("查得到状态，且是 0-7 之间的整数", isinstance(st, int) and -1 < st < 8, f"拿到 {st!r}")
ck("5 = 可通知", tray.can_notify(5) is True)
ck("2 = 全屏程序在跑，不许弹", tray.can_notify(2) is False)
ck("3 = 独占全屏游戏，不许弹", tray.can_notify(3) is False)
ck("别的状态一律按不许弹处理（宁可压着）", tray.can_notify(6) is False)

print("二、进程活着还是死了")
ck("自己还活着", tray.process_alive(os.getpid()) is True)
ck("0 号 pid 不算活着", tray.process_alive(0) is False)
ck("不存在的 pid 不算活着", tray.process_alive(999999) is False)

p = spawn(30)
try:
    ck("刚起的子进程算活着", tray.process_alive(p.pid) is True)
finally:
    p.kill()
    p.wait()

print("三、等它结束")
p = spawn(3)
t0 = time.time()
ck("等到了它退出", tray.wait_process_exit(p.pid) is True)
cost = time.time() - t0
ck("等的是真时长（2.5-8 秒之间）", 2.5 <= cost <= 8.0, f"实际 {cost:.1f}s")
ck("退出之后就不再算活着", tray.process_alive(p.pid) is False)

t0 = time.time()
ck("pid 早就不存在：立刻返回 True", tray.wait_process_exit(999999) is True)
ck("而且是立刻（不到 1 秒）", time.time() - t0 < 1.0, f"用了 {time.time()-t0:.2f}s")

p = spawn(30)
try:
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    t0 = time.time()
    ck("被叫停时返回 False（托盘要退出了，别死等）",
       tray.wait_process_exit(p.pid, stop) is False)
    cost = time.time() - t0
    ck("叫停后 3 秒内收手（分片等待起作用了）", cost < 3.5, f"用了 {cost:.1f}s")
finally:
    p.kill()
    p.wait()

print("四、源码约定（防以后改回去）")
src = open(os.path.join(ROOT, "tray.py"), encoding="utf-8").read()
body = src.split("def _maybe_remind")[1].split("def _stop_hold")[0]
ck("压着时先分清是「全屏」还是别的（锁屏没有进程可等）",
   "QUNS_BUSY" in body and "QUNS_RUNNING_D3D_FULL_SCREEN" in body)
ck("全屏时盯的是前台那个进程", "_hold_until_exit(pid)" in body)
ck("盯的线程用的是分片等待（能收手）",
   "wait_process_exit(pid, stop)" in src)
ck("提醒循环用 wait(60) 而不是 sleep(60)，才能被立刻叫醒",
   "self._hold_wake.wait(60)" in src and "time.sleep(60)" not in src)
ck("压着时不写「已提醒」标记（否则他从游戏出来就再也等不到）",
   "self._fill_mark(" not in src.split("def _maybe_remind")[1].split("def _stop_hold")[0])
ck("句柄声明了 argtypes（不声明会在 64 位下被截断，永远超时）",
   "kernel32.WaitForSingleObject.argtypes" in src
   and "kernel32.OpenProcess.restype = wt.HANDLE" in src)

print("五、真跑一遍：压着 → 那个程序关掉 → 立刻醒")
rt = tray.Runtime({"server_port": 45231})
calls = []
rt._remind_once = lambda *a, **k: calls.append(a[0])
real = (tray.can_notify, tray.notify_state, tray.foreground_pid, tray.log)
p = spawn(30)
try:
    tray.log = lambda msg: None          # 别把测试的日志写进用户的 tray.log
    tray.can_notify = lambda state=None: False
    tray.notify_state = lambda: tray.QUNS_BUSY
    tray.foreground_pid = lambda: p.pid

    rt._maybe_remind([("2026-11-06/due", "到点了", "标题", "正文", "2026-11-06")])
    ck("全屏时先压着，一条都没弹", calls == [], f"弹了 {calls}")
    ck("记住在等哪个进程", rt._hold_pid == p.pid, f"记的是 {rt._hold_pid}")
    ck("闹钟还没响", rt._hold_wake.is_set() is False)

    p.kill()
    p.wait()
    ck("那个程序一关，四秒内把提醒循环叫醒", rt._hold_wake.wait(4) is True)
    ck("叫醒本身不弹卡（弹不弹由循环重新判断）", calls == [])

    tray.can_notify = lambda state=None: True
    rt._maybe_remind([("2026-11-06/due", "到点了", "标题", "正文", "2026-11-06")])
    ck("能弹了就真弹了", calls == ["2026-11-06/due"], f"弹了 {calls}")
    ck("弹完不再盯着谁", rt._hold_pid == 0)
finally:
    tray.can_notify, tray.notify_state, tray.foreground_pid, tray.log = real
    if p.poll() is None:
        p.kill()
        p.wait()

print()
print(f"全部通过（共 {OK} 项）")
