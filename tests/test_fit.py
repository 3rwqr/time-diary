# -*- coding: utf-8 -*-
"""「卡片高矮跟着内容走」的自测。

    python tests/test_fit.py

为什么单独一份：这件事两头各有一半约定 ——
  · 页面（app.js）说"这张卡只要这么高"（`·fitNNN`）或者"我要满高"（`·full`），
    挂在窗口标题上；
  · 托盘（tray.py）开窗之前先按"有没有空档"定高度（`card_aim_h`），
    开出来之后再照页面说的两个方向对一遍（`_sync_card`）。
任何一头改了口径，另一头不会报错，只会静悄悄退回"下面一大片照片"，
或者更糟——把内容裁掉半截。所以这里既测算术，也测两边的源码约定。

测什么：
  一 读窗口标题里的 fit / full（托盘那一头）
  二 改多大（纯算术：差值的正负、上下限）
  三 摆位：矮卡片仍然贴屏幕底部
  四 开窗之前先定高度（预判错了才会闪）
  五 源码约定：页面怎么报、托盘两个方向都对
"""
import os
import sys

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


print("一、从窗口标题里读「只要这么高」/「要满高」")
orig_text = tray.card_text
tray.card_text = lambda hwnd: "补一下·430x400@1"
ck("没报 fit 就是 0（＝别管，占满）", tray.card_want_h(1) == 0)
ck("没报 full 就不是满高", tray.card_wants_full(1) is False)
tray.card_text = lambda hwnd: "补一下·430x140@1·fit127"
ck("报了就按那个数读", tray.card_want_h(1) == 127)
ck("视口尺寸照旧读得出来", tray.card_viewport(1) == (430, 140, 1.0))
ck("带 fit 的不算满高", tray.card_wants_full(1) is False)
tray.card_text = lambda hwnd: "补一下·430x400@1.25·fit180"
ck("带小数缩放也读得出来", tray.card_want_h(1) == 180)
tray.card_text = lambda hwnd: "补一下·430x400@1·full"
ck("·full 认得出来（要填空档那张）", tray.card_wants_full(1) is True)
ck("·full 的时候没有 fit 数字", tray.card_want_h(1) == 0)
tray.card_text = lambda hwnd: ""
ck("标题空着不炸，返回 0", tray.card_want_h(1) == 0)
ck("标题空着也不算满高", tray.card_wants_full(1) is False)
tray.card_text = orig_text

print("二、窗口该改多大（纯算术）")
dw, dh = tray.card_size_delta((430, 400, 1.0))
ck("正好 430×400：一像素都不用改", (dw, dh) == (0, 0), f"拿到 {(dw, dh)}")
dw, dh = tray.card_size_delta((430, 390, 1.0))
ck("视口矮了 10 → 窗口要加 10", (dw, dh) == (0, 10), f"拿到 {(dw, dh)}")
dw, dh = tray.card_size_delta((430, 400, 1.0), want_h=140)
ck("卡只要 140 高 → 窗口要减 260", (dw, dh) == (0, -260), f"拿到 {(dw, dh)}")
ck("want_h 不许比 CARD_MIN_H 更矮（再矮就成了贴条）",
   tray.card_size_delta((430, 400, 1.0), want_h=40)[1] == tray.CARD_MIN_H - 400)
ck("want_h 也不许比 CARD_H 更高（要填空档那张就 400）",
   tray.card_size_delta((430, 400, 1.0), want_h=900)[1] == 0)
ck("缩放 1.25 时按实际像素算（500×500 视口 → 宽要减 70）",
   tray.card_size_delta((400, 400, 1.25))[0] == tray.CARD_W - 500)

print("三、摆位：矮卡片照样贴屏幕底部")
wa = tray.work_area()
tx, ty = tray.card_target(140)
ck("x 还是右边的边距", tx == max(0, wa.right - tray.CARD_W - tray.CARD_GAP))
ck("矮卡片的底边 = 桌面底 − 留白",
   ty + 140 == wa.bottom - tray.CARD_GAP, f"y={ty} 底={ty + 140} 桌底={wa.bottom}")
tx2, ty2 = tray.card_target()
ck("不给高度时按满高算（老行为不变）", ty2 == wa.bottom - tray.CARD_H - tray.CARD_GAP)
ck("矮卡片比满高卡片更靠下", ty > ty2)

print("四、开窗之前就定高度（预判对了才不会闪）")
ck("这一天没空档 → 直接按收尾卡的高度开",
   tray.card_aim_h({"gaps": []}) == tray.CARD_SHORT_H)
ck("还有空档 → 满高",
   tray.card_aim_h({"gaps": [{"start": "09:00", "end": "09:10"}]}) == tray.CARD_H)
ck("gaps 字段缺失也当满高（宁可多留空，不能把要填的卡裁掉）",
   tray.card_aim_h({}) == tray.CARD_H)
ck("服务端没回话（None）也当满高", tray.card_aim_h(None) == tray.CARD_H)
ck("收尾卡高度在上下限之间，不是一条",
   tray.CARD_MIN_H <= tray.CARD_SHORT_H < tray.CARD_H,
   f"下限 {tray.CARD_MIN_H} 收尾 {tray.CARD_SHORT_H} 满高 {tray.CARD_H}")
ck("收尾卡高度够装下页面量出来的 127", tray.CARD_SHORT_H >= 127)
ck("跟 127 差在容差（8 像素）以内 —— 开出来就不用再动",
   abs(tray.CARD_SHORT_H - 127) <= 8)
ck("按收尾高度改大小时不会被下限夹走",
   tray.card_size_delta((430, 400, 1.0), want_h=tray.CARD_SHORT_H)[1]
   == tray.CARD_SHORT_H - 400)

print("五、源码约定（防以后改回去）")
app = open(os.path.join(ROOT, "ui", "static", "app.js"), encoding="utf-8").read()
src = open(os.path.join(ROOT, "tray.py"), encoding="utf-8").read()
ck("页面把 fit 挂在窗口标题上", "·fit${need}" in app)
ck("页面也会说「我要满高」", '"·full"' in app)
ck("页面有 miniNeed 这个量法", "function miniNeed()" in app)
ck("正在补全那张报满高（有 .fillcard → -1）",
   'bar.querySelector(".fillcard")) return -1' in app)
ck("量的是最后一个子元素的下边缘，不是 scrollHeight",
   "last.getBoundingClientRect().bottom - box.top" in app)
ck("「没有空档要补」那张会报数", "这一天已经没有空档要补了" in app
   and app.count("if (MINI) miniTitle();") >= 2)
ck("托盘开窗时先查有没有空档（不是先按 400 开出来再改）",
   "aim = card_aim_h(self._fill_status(date))" in src)
ck("开窗的 --window-size 用的是 aim", "aim + cap + bezel" in src)
ck("摆位也按 aim 算（矮卡片仍然贴底）", "tx, ty = card_target(aim)" in src)
ck("裁剪那一步对齐的也是 aim", "== aim:" in src)
ck("托盘开卡时对一次（第六步）", "self._sync_card(hwnd, vp, wait=" in src)
ck("托盘盯着卡的时候也对（补完最后一段那张只活三秒）",
   "self._sync_card(hwnd)" in src)
ck("两个方向都动：高的收、矮的长回去", "if abs(cur - want) <= 8" in src)
ck("收矮之后重新裁一刀（不然裁剪区还是旧高度）",
   "nxt = wait_viewport(hwnd, differ=vp)\n        clip_card(hwnd, nxt or vp)" in src)
ck("没人理就收掉的检查没被高矮这摊挤掉", "CARD_IDLE_MAX_S" in src)

print()
print(f"全部通过（共 {OK} 项）")
