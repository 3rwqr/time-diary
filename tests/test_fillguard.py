# -*- coding: utf-8 -*-
"""「到点了把界面端到眼前」的自测（2026-11-05）。

    python tests/test_fillguard.py

背景：用户报「昨晚 23:30 没提醒、今早开机也没提醒」。查出来提醒本身没问题，
它住在页面右下角，而页面只在他点托盘图标时才存在。所以他选了：
到点时如果界面没开，程序自己打开。

这里测的是托盘那半边（tray.py 的 Runtime.fill_guard / _remind_once）：
  一 问服务端能不能拿到 due / missed（起一个假服务）
  二 服务连不上时不乱开窗口
  三 "今天已经端过"记在磁盘上，重启托盘还记得
  四 同一天第二次不再端；换一天会重新端
  五 标记文件只留最近 12 条
"""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tray                      # noqa: E402

OK = 0
PORT = 45991


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


class Handler(http.server.BaseHTTPRequestHandler):
    body = {}
    card = {"date": ""}          # /api/fill/card 回什么（托盘取件那条）

    def do_GET(self):
        if not self.path.startswith("/api/fill"):
            self.send_error(404)
            return
        if self.path.startswith("/api/fill/card"):
            raw = json.dumps(Handler.card, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        # 路径里带哪天，就回哪天预设的那份
        day = self.path.split("date=")[-1] if "date=" in self.path else ""
        data = self.body.get(day, {"due": False, "missed": False})
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def main():
    tmp = tempfile.mkdtemp(prefix="fillguard-")
    srv = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    # 标记文件指到临时目录，不碰真实的 logs/.fill-opened
    tray.FILL_MARK = os.path.join(tmp, ".fill-opened")
    # 日志也别写进真的 tray.log（测一次就多两行，看日志的人会以为真弹过）
    tray.TRAY_LOG = os.path.join(tmp, "tray.log")
    # 不真的开窗口 / 不真的找窗口
    opened = []
    tray.find_ui_window = lambda name: None

    rt = tray.Runtime({"server_port": PORT, "app_name": "时间日记"})
    rt.open_ui = lambda fill="": opened.append(fill)
    rt._post_pending = lambda d: True      # 「要补哪天」递到服务端那一步单独测（【十三】）
    # ★ 2026-11-06 晚（用户第四十一轮）：提醒改成"直接开小窗"了，
    #   这里必须拦掉真开窗 —— 不然跑一次测试就在屏幕上冒一张卡。
    cards = []
    rt.open_fill_card = lambda d="": (cards.append(d), True)[1] if d else False
    real_find_card0 = tray.find_card_window
    tray.find_card_window = lambda *a, **k: None   # 屏幕上没有卡（_card_busy 看这个）

    try:
        print("【一】问服务端要 due / missed")
        Handler.body = {"2026-11-04": {"missed": True, "gaps": [1, 2, 3]},
                        "2026-11-05": {"due": False, "missed": False}}
        st = rt._fill_status("2026-11-04")
        ck("拿得到昨天那份", st and st.get("missed") is True, str(st))
        ck("空档条数跟着回来", len(st.get("gaps") or []) == 3, str(st))

        print("【二】服务连不上时不乱开窗口")
        dead = tray.Runtime({"server_port": 45992, "app_name": "时间日记"})
        dead.open_ui = lambda: opened.append("dead")
        ck("_fill_status 返回 None", dead._fill_status("2026-11-05") is None)
        ck("_remind_once 不动手", dead._remind_once("x/due", "试") is False)
        ck("没有开过窗口", "dead" not in opened, str(opened))

        print("【三】端过一次就记在磁盘上")
        ck("第一次会开小窗",
           rt._remind_once("2026-11-05/missed", "昨天还有几段",
                           "昨天还有几段没记上", "3 段空着", "2026-11-05") is True)
        ck("小窗开了一次、补的是那一天", cards == ["2026-11-05"], str(cards))
        ck("没走「打开界面」那条老路", not opened, str(opened))
        ck("标记落盘了", os.path.isfile(tray.FILL_MARK))

        print("【四】同一天第二次不再端；换一天重新端")
        ck("同一天不再开", rt._remind_once("2026-11-05/missed", "昨天还有几段",
                                          "昨天还有几段没记上", "3 段空着",
                                          "2026-11-05") is False)
        ck("小窗还是只开了 1 次", len(cards) == 1, str(cards))
        ck("换一天会再开", rt._remind_once("2026-11-06/due", "到点了",
                                          "该补一下今天了", "今天还有 2 段",
                                          "2026-11-06") is True)
        ck("小窗开了 2 次", cards == ["2026-11-05", "2026-11-06"], str(cards))

        print("【五】标记只留最近 12 条")
        for i in range(20):
            rt._fill_mark(f"2026-12-{i + 1:02d}/due")
        with open(tray.FILL_MARK, encoding="utf-8") as f:
            lines = [x for x in f.read().splitlines() if x]
        ck("最多 12 行", len(lines) == 12, str(len(lines)))
        ck("留的是最近的", lines[-1].startswith("2026-12-20"), lines[-1])

        # ── 2026-11-06 晚（用户第四十一轮）：
        #    「不要（那条系统通知），直接出现（补全小窗）」。
        #    那条通知本来就是多余的中间人：它也占一眼右下角，点它出来的还是同一张卡。
        print("【六】直接开小窗，不再先弹那条系统通知")
        seen = []

        def fake_notify(title, text, fill_date=""):
            seen.append((title, text, fill_date))
            return True

        rt.notifier = fake_notify
        n0 = len(opened)
        ck("提醒照发", rt._remind_once("2026-11-07/missed", "昨天还有几段",
                                      "昨天还有几段没记上", "3 段空着",
                                      "2026-11-07") is True)
        ck("开的是那一天的卡", cards[-1] == "2026-11-07", str(cards))
        ck("没弹系统通知", not seen, str(seen))
        ck("也没打开界面", len(opened) == n0, str(opened))

        print("【七】小窗开不出来，才退回系统通知（不许静默失败）")
        seen.clear()
        rt.open_fill_card = lambda d="": False
        rt.notifier = fake_notify
        ck("照样算提醒过了",
           rt._remind_once("2026-11-08/due", "到点了",
                           "该补一下今天了", "今天还有 2 段", "2026-11-08") is True)
        ck("发了通知", seen and seen[-1][0] == "该补一下今天了", str(seen))
        ck("通知里带着那一天（点它还能落到补全）",
           seen and seen[-1][2] == "2026-11-08", str(seen))

        print("【八】通知自己抛异常，也不许把提醒这条线带死")

        def boom(t, x, d=""):
            raise RuntimeError("炸了")

        rt.notifier = boom
        n1 = len(opened)
        ck("照样算提醒过了",
           rt._remind_once("2026-11-09/due", "到点了", "标题", "正文",
                           "2026-11-09") is True)
        ck("退回打开了界面", len(opened) == n1 + 1, str(opened))

        # ── 全屏游戏这一条是实测出来的：用户玩《肉鸽游戏》时，
        #    气泡和自绘窗口都"创建成功"，屏幕上却什么都没有。
        print("【九】能不能弹，先问系统")
        ck("5 = 可以弹", tray.can_notify(5) is True)
        ck("2（全屏程序）= 不能", tray.can_notify(2) is False)
        ck("3（D3D 全屏）= 不能", tray.can_notify(3) is False)
        ck("1（锁屏/屏保）= 不能", tray.can_notify(1) is False)

        print("【十】全屏时先压着，不记「已提醒」")
        calls = []
        rt.notifier = lambda t, x, d="": (calls.append(t), True)[1]
        tray.can_notify = lambda state=None: False
        rt._maybe_remind([("2026-12-25/missed", "昨天还有几段",
                           "昨天还有几段没记上", "4 段空着")])
        ck("压着的时候不弹", not calls, str(calls))
        with open(tray.FILL_MARK, encoding="utf-8") as f:
            marked = f.read()
        ck("也没写标记（从游戏出来还能等到）", "2026-12-25/missed" not in marked)

        tray.can_notify = lambda state=None: True
        rt._maybe_remind([("2026-12-25/missed", "昨天还有几段",
                           "昨天还有几段没记上", "4 段空着")])
        ck("回到桌面就弹了", calls == ["昨天还有几段没记上"], str(calls))
        with open(tray.FILL_MARK, encoding="utf-8") as f:
            ck("这次记上标记了", "2026-12-25/missed" in f.read())

        print("【十一】通知发不出去时改走自绘卡片")
        t2 = tray.Tray({"app_name": "时间日记"}, rt)
        t2.hwnd = 1
        used = []
        t2.popup = lambda a, b: (used.append("popup"), True)[1]
        t2.balloon = lambda a, b: (used.append("balloon"), True)[1]

        tray.toast_enabled = lambda: False      # 系统通知被关着（这台机器就是）
        tray.can_notify = lambda state=None: True
        ck("通知关着 -> 自绘", t2._deliver("标题", "正文") is True
           and used[-1] == "popup", str(used))

        tray.toast_enabled = lambda: True
        tray.can_notify = lambda state=None: False   # 全屏游戏
        t2._deliver("标题", "正文")
        ck("全屏中 -> 自绘", used[-1] == "popup", str(used))

        tray.can_notify = lambda state=None: True
        t2._deliver("标题", "正文")
        ck("都允许 -> 用系统通知", used[-1] == "balloon", str(used))

        # ── 用户报过：「桌面右下角被你这个占用了，要求只在有弹窗的时候占用」。
        #    查出来是我调试时留下的一支探针窗口没关（TdProbeTopWnd）。
        #    但代码也得自己扛住：卡片只活 9 秒，超时就强制收，不许常驻。
        print("【十二】提示卡片只在弹的那几秒占屏幕右下角")
        real_u, real_g, real_k = tray.user32, tray.gdi32, tray.kernel32
        real_area = tray.work_area

        class _FakeU:
            def __init__(self):
                self.live = set()
                self.created = []          # (x, y, w, h)
                self.destroyed = []
                self.timer_ms = []
                self.killed = []
                self.n = 100

            def IsWindow(self, h):
                return h in self.live

            def CreateWindowExW(self, *a):
                x, y, w, h = a[4], a[5], a[6], a[7]
                self.n += 1
                self.live.add(self.n)
                self.created.append((x, y, w, h))
                return self.n

            def SetWindowRgn(self, h, r, redraw):
                return 1

            def SetLayeredWindowAttributes(self, h, key, alpha, flags):
                return 1

            def ShowWindow(self, h, cmd):
                return 1

            def SetTimer(self, h, tid, ms, cb):
                self.timer_ms.append(ms)
                return tid

            def KillTimer(self, h, tid):
                self.killed.append(tid)

            def DestroyWindow(self, h):
                self.destroyed.append(h)
                self.live.discard(h)
                return 1

            def GetSystemMetrics(self, i):
                return 1920 if i == 0 else 1080

            def RegisterWindowMessageW(self, name):
                return 0xC001

        class _FakeG:
            def CreateRoundRectRgn(self, *a):
                return 1

        class _FakeK:
            def GetModuleHandleW(self, name):
                return 1

        try:
            tray.user32, tray.gdi32, tray.kernel32 = _FakeU(), _FakeG(), _FakeK()
            tray.work_area = lambda: tray.wt.RECT(0, 0, 1920, 1040)   # 任务栏 40 高
            t3 = tray.Tray({"app_name": "时间日记"}, rt)
            fu = tray.user32

            ck("没通知的时候，一个窗口都不建", not fu.created)
            ck("也没有常驻句柄", t3._popup is None)

            t3._popup_text = ("标题", "正文")
            t3._show_popup()
            ck("要弹的时候才建窗口", len(fu.created) == 1, str(fu.created))
            x, y, w, h = fu.created[0]
            ck("贴在可用桌面右下角（不压任务栏）",
               (x, y) == (1920 - 400 - 24, 1040 - 104 - 16), f"{x},{y}")
            ck("自带 9 秒后自己收", fu.timer_ms == [tray.POPUP_MS], str(fu.timer_ms))

            fu.live.add(999)                     # 假装时间没过
            t3._popup_at = __import__("time").time()
            t3._sweep_popup()
            ck("没到寿数就先留着", not fu.destroyed)

            t3._popup_at -= tray.POPUP_MAX_S + 1
            t3._sweep_popup()
            ck("超时就算定时器没到也强制收掉", len(fu.destroyed) == 1, str(fu.destroyed))
            ck("收掉后不再持有句柄", t3._popup is None)

            fu.live.clear()                      # 清掉刚才手塞的假句柄
            t3._show_popup()
            t3._show_popup()                     # 连弹两次
            ck("同时屏幕上最多一张", len(fu.live) == 1, str(fu.live))

            fu.destroyed.clear()
            t3._popup = 4242                     # 窗口已经被人销毁了
            t3._sweep_popup()
            ck("窗口没了就只清句柄，不瞎销毁", not fu.destroyed and t3._popup is None)
            t3._drop_popup()
            ck("收卡片可以重复调", t3._popup is None)
        finally:
            tray.user32, tray.gdi32, tray.kernel32 = real_u, real_g, real_k
            tray.work_area = real_area

        # 真 API 再问一次：可用桌面不能比整屏还大（说明确实读到了）
        wa = tray.work_area()
        ck("可用桌面读得出来", wa.right > 0 and wa.bottom > 0, str(wa))
        ck("可用桌面不含任务栏", wa.bottom <= tray.user32.GetSystemMetrics(1),
           f"{wa.bottom} vs {tray.user32.GetSystemMetrics(1)}")

        # ── 2026-11-06（用户第三十七轮）：
        #    「点右下角打开页面补全之后并没有给我前一天时间段让我补，
        #      而是给我打开页面了」。点通知得落到那一天上。
        print("【十三】点通知要落到「补哪一天」上")
        real_dt = tray.datetime
        today = real_dt(2026, 11, 6, 13, 0)          # 固定一个"现在"，别让测试跟日历跑
        tray.datetime = type("D", (), {
            "now": staticmethod(lambda: today)})

        opens, posted, cards = [], [], []
        real_open_ui = tray.Runtime.open_ui.__get__(rt, tray.Runtime)
        rt.open_ui = lambda fill="": opens.append(fill)
        rt._post_pending = lambda d: (posted.append(d), True)[1]
        rt.open_fill_card = lambda d="": (cards.append(d), True)[1]

        def status_of(date):
            return {"2026-11-05": {"missed": True, "due": False, "gaps": [1] * 7},
                    "2026-11-06": {"missed": False, "due": False, "gaps": [1] * 2},
                    }.get(date, {"missed": False, "due": False, "gaps": []})

        rt._fill_status = status_of

        round1 = rt._fill_round()
        ck("欠账那条带着「要补哪天」", round1 and round1[0][4] == "2026-11-05",
           str(round1))

        rt.remind_fill("2026-11-05")
        ck("先开小窗，不甩给他一整张记录表", cards == ["2026-11-05"], str(cards))
        ck("开了小窗就不再打开界面", not opens, str(opens))
        ck("也不往页面递话（小窗自己知道补哪天）", not posted, str(posted))

        cards.clear()
        rt.remind_fill("")            # 老路径 / 试弹：没带日期
        ck("没带日期就按当前实情算（昨天欠着）", cards == ["2026-11-05"], str(cards))

        cards.clear(); opens.clear(); posted.clear()
        rt.open_fill_card = lambda d="": False        # 小窗开不出来（没装 Edge 之类）
        rt.remind_fill("2026-11-05")
        ck("开不出小窗就退回打开界面", opens[-1] == "2026-11-05", str(opens))
        ck("退回时先把日期递给页面", posted == ["2026-11-05"], str(posted))

        posted.clear(); opens.clear()
        rt._fill_status = lambda d: {"missed": False, "due": False, "gaps": []}
        rt.remind_fill("")
        ck("什么都不欠时只打开界面，不递话", not posted and opens[-1] == "",
           f"{posted} {opens}")

        print("【十四】URL 上带不带那一天")
        urls = []
        real_startfile, real_popen = tray.os.startfile, tray.subprocess.Popen
        try:
            rt.open_ui = real_open_ui
            rt.port = 45231
            tray.find_ui_window = lambda name: 0
            tray.find_edge = lambda: ""
            tray.os.startfile = lambda u: urls.append(u)
            tray.subprocess.Popen = lambda *a, **k: urls.append(a[0][0])
            rt.open_ui("2026-11-05")
            ck("新开窗口时地址里点名了那一天",
               urls and "?fill=2026-11-05" in urls[-1], str(urls))
            urls.clear()
            rt.open_ui()
            ck("没什么要补时地址是干净的",
               urls and "?fill" not in urls[-1], str(urls))
        finally:
            tray.os.startfile = real_startfile
            tray.subprocess.Popen = real_popen

        # ── 2026-11-06（用户第三十八轮）：
        #    「点开始补全后直接把图片这个放在桌面右下角，
        #      而不是先打开这个界面，出现这个界面的右下角」
        print("【十五】补全卡片直接开到屏幕右下角")
        rt.__dict__.pop("open_fill_card", None)      # 【十三】把它换成了假的
        got, closed, placed = {}, [], []
        real_find_card = tray.find_card_window
        real_post_msg = tray.user32.PostMessageW
        real_setpos = tray.user32.SetWindowPos
        real_area2 = tray.work_area
        real_show = tray.user32.ShowWindow
        real_place = tray.place_card
        real_clip = tray.clip_card

        class _Popen:
            def __init__(self, args, **kw):
                got["args"] = args
                got["kw"] = kw

        try:
            tray.find_edge = lambda: r"C:\fake\msedge.exe"
            tray.subprocess.Popen = _Popen
            rt.cfg["open_browser_app_mode"] = True
            rt.port = PORT
            rt.__dict__.pop("_place_card_soon", None)
            rt._place_card_soon = lambda tries=32: None   # 别真起线程去等窗口

            ck("没给日期就什么都不开", rt.open_fill_card("") is False)

            tray.find_card_window = lambda *a, **k: 777           # 假装上一张还开着
            tray.user32.PostMessageW = lambda h, m, w, l: closed.append((h, m))
            ck("开得出来", rt.open_fill_card("2026-11-05") is True)
            ck("上一张先收掉（不然会停在「上一次那天」）",
               closed and closed[-1] == (777, tray.WM_CLOSE), str(closed))
            args = got.get("args") or []
            ck("走的是 Edge 应用模式",
               args and args[0] == r"C:\fake\msedge.exe"
               and args[1].startswith("--app="), str(args))
            ck("地址落在补的那一天、并且是 mini 形态",
               "fill=2026-11-05" in args[1] and "mini=1" in args[1], str(args))
            # ★ 2026-11-06 深夜：窗口改成比卡片**大一圈**了 —— Chromium 应用模式
            #   自己画一条标题栏（改窗口样式去不掉），所以窗口开出来之后要裁掉
            #   那一圈（`clip_card`）。这里验"开出来的窗口装得下卡片"。
            # ★ 2026-11-07 凌晨（第五十九层）改成验**开的时候高度就对**：
            #   这一天没空档 ⇒ 页面画的是那张四行字的收尾卡（128 高），窗口就该
            #   按 128 开；先按 400 开出来再收矮，那一下就是用户说的
            #   「还是会闪一下，你要从根源上修」。
            def _size(args_):
                for a in args_ or []:
                    if a.startswith("--window-size="):
                        try:
                            w_, h_ = a.split("=", 1)[1].split(",")
                            return int(w_), int(h_)
                        except ValueError:
                            return 0, 0
                return 0, 0

            ww, wh = _size(args)
            ck("窗口比卡片宽一圈（那圈等下会被裁掉）", ww > tray.CARD_W, str(args))
            ck("没空档 → 窗口按收尾卡的高度开（不是先 400 再收矮）",
               tray.CARD_SHORT_H <= wh < tray.CARD_H,
               f"开出来的高度 {wh}，收尾卡 {tray.CARD_SHORT_H}、满高 {tray.CARD_H}")

            # 反过来：这一天还有空档 → 按满高开（页面要画那张"要填空档"的卡，
            # 开矮了就是把内容裁掉）
            got.clear()
            tray.find_card_window = lambda *a, **k: None
            rt._fill_status = lambda d: {"gaps": [{"start": "09:00", "end": "09:10"}]}
            try:
                ck("有空档时也开得出来", rt.open_fill_card("2026-11-05") is True)
                ww2, wh2 = _size(got.get("args"))
                ck("有空档 → 照满高开（不能把要填的卡裁掉半截）",
                   wh2 > tray.CARD_H, f"开出来的高度 {wh2}")
            finally:
                rt.__dict__.pop("_fill_status", None)      # 换回真实现
            # ★ 2026-11-06 晚（用户第四十轮）：「每次点一下这个，屏幕左边会闪一下界面」。
            #   Edge 已在跑时大小/位置参数会被整个忽略 → 窗口先在左上角以
            #   945×1060 露一次脸。独立 user-data-dir 让它另起进程，参数才作数。
            ck("带独立的数据目录（不然窗口参数会被 Edge 整个忽略）",
               any(a.startswith("--user-data-dir=") for a in args), str(args))
            ck("一开始就点名右下角",
               any(a.startswith("--window-position=") for a in args), str(args))
            # ★ 2026-11-06 深夜第四十二轮改的：上一轮这里是"启动时必须带
            #   STARTUPINFO + SW_HIDE 隐身"。实测两条都不成立 ——
            #   ① 隐身不管位置：带不带 SW_HIDE，第一帧都是 (1478,628)，
            #      位置是 `--window-position` + 独立 profile 给的；
            #   ② 隐身穿不住抢焦点：两种开法都是"它成了前台"。
            #   而隐身还多一个风险：窗口的可见性变成我们的责任，
            #   `_place_card_soon` 万一没跑起来，卡片永远不出现（最难查的那种）。
            #   所以现在断言反过来：**不许**再带 STARTUPINFO 去藏它。
            si = (got.get("kw") or {}).get("startupinfo")
            ck("不再隐身启动（否则看不见的那一下没人负责把它显出来）",
               si is None, str(si))

            got.clear()
            tray.find_card_window = lambda *a, **k: None
            ck("没有旧窗口也开得出来",
               rt.open_fill_card("2026-11-04") is True and got.get("args"))
            ck("没有旧窗口时不发关闭消息", len(closed) == 1, str(closed))

            # 摆位置 / 裁剪：这才是最终说了算的一层
            # （命令行的 --window-position 在"同名旧窗口存在"时会被 Chromium 忽略；
            #  而 Chromium 自画的标题栏只能靠 SetWindowRgn 裁掉）
            def fake_setpos(h, after, x, y, w, hh, flags):
                placed.append((h, x, y, w, hh, flags))
                return 1

            real_metrics = tray.card_metrics
            real_rgn = tray.user32.SetWindowRgn
            real_mkrgn = tray.gdi32.CreateRectRgn
            boxes = []

            def fake_mkrgn(l, t, r, b):
                boxes.append((l, t, r, b))
                return 12345

            tray.user32.SetWindowPos = fake_setpos
            tray.user32.SetWindowRgn = lambda h, rg, redraw: 1
            tray.gdi32.CreateRectRgn = fake_mkrgn
            tray.work_area = lambda: tray.wt.RECT(0, 0, 1920, 1040)
            # 一个"刚从 Edge 出来"的窗口：444×437，客户区 430×430，
            # 客户区原点比窗口左上角偏 (7,0)
            tray.card_metrics = lambda h: {
                "x": 100, "y": 200, "w": 444, "h": 437,
                "offx": 7, "top": 0, "cw": 430, "ch": 430,
            }
            ck("裁得动", tray.place_card(888) is True)
            h, x, y, w, hh, flags = placed[-1]
            ck("钉在可用桌面的右下角（按卡片算，不是按窗口）",
               (x, y) == (1920 - tray.CARD_W - tray.CARD_GAP - 7,
                          1040 - tray.CARD_H - tray.CARD_GAP - 30),
               str(placed[-1]))
            ck("置顶，但不抢焦点，也不自己露脸（露脸归调用方管）",
               h == 888 and (flags & tray.SWP_NOACTIVATE)
               and not (flags & tray.SWP_SHOWWINDOW), hex(flags))
            l, t, r, b = boxes[-1]
            ck("裁出来的那一块正好是卡片（标题栏那 30 像素被切掉）",
               (r - l, b - t) == (tray.CARD_W, tray.CARD_H), str(boxes[-1]))
            ck("裁的位置从视口顶开始（客户区高 − 视口高）",
               (l, t) == (7, 0 + 430 - tray.CARD_H), str(boxes[-1]))

            # 页面报来的视口尺寸要能直接用（不用再猜标题栏多高）
            tray.card_metrics = lambda h: {
                "x": 0, "y": 0, "w": 434, "h": 430,
                "offx": 7, "top": 0, "cw": 430, "ch": 430,
            }
            ck("按页面报的视口裁（390 高就裁 390，不硬按 400）",
               tray.clip_card(888, (416, 390, 1.0)) is True
               and (boxes[-1][3] - boxes[-1][1]) == 390, str(boxes[-1]))

            # 改窗口大小的算法：视口差多少，窗口就改多少（一步到位）
            tray.card_metrics = lambda h: {
                "x": 10, "y": 20, "w": 444, "h": 437,
                "offx": 7, "top": 0, "cw": 430, "ch": 400,
            }
            placed.clear()
            ck("视口小 10 像素，窗口就加 10", tray.resize_card(888, (420, 395, 1.0)) is True
               and (placed[-1][3], placed[-1][4]) == (454, 442), str(placed[-1]))
            ck("大小已经对了就不动它", tray.resize_card(888, (430, 400, 1.0)) is False)
            tray.card_metrics = real_metrics
            tray.user32.SetWindowRgn = real_rgn
            tray.gdi32.CreateRectRgn = real_mkrgn
            ck("没有窗口时不瞎摆", tray.place_card(None) is False)

            # ★ 2026-11-06 深夜：这条线程现在做三件事 —— 先估着裁一刀挡住窗框、
            #   等页面报视口把大小改准、再按真值裁一次；最后把焦点还回去。
            #   它**不再**负责"先藏再露脸"（那是上一轮的做法，隐身穿不住抢焦点）。
            tray.place_card = real_place
            order = []
            tray.user32.ShowWindow = lambda h, c: (order.append((h, c)), 1)[1]
            tray.find_card_window = lambda *a, **k: 999
            real_wait = tray.wait_viewport
            tray.wait_viewport = lambda *a, **k: None       # 假装页面一直没报数
            rt.__dict__.pop("_place_card_soon", None)
            rt._place_card_soon(tries=2)
            ck("页面没报视口也不许把卡片留在看不见的状态",
               order == [(999, tray.SW_SHOWNOACTIVATE)], str(order))
            tray.wait_viewport = real_wait

            # 报上来了就按真值裁（不再估）
            vp_seen = []
            tray.wait_viewport = lambda hwnd, differ=None, tries=100: (428, 405, 1.0)
            tray.clip_card = lambda h, vp=None, **k: (vp_seen.append(vp), True)[1]
            rt.__dict__.pop("_place_card_soon", None)
            rt._place_card_soon(tries=2)
            ck("页面报的视口会被拿去裁", vp_seen and vp_seen[-1] is not None,
               str(vp_seen))
            tray.clip_card = real_clip
            tray.wait_viewport = real_wait

            # 取件：服务端说没有就什么都不做，说有就开窗
            Handler.card = {"date": ""}
            ck("没人点的时候取不到东西", rt._take_card() == "")
            Handler.card = {"date": "2026-11-05"}
            ck("有人点了就取到那一天", rt._take_card() == "2026-11-05")
        finally:
            tray.find_card_window = real_find_card
            tray.user32.PostMessageW = real_post_msg
            tray.user32.SetWindowPos = real_setpos
            tray.work_area = real_area2
            tray.user32.ShowWindow = real_show
            tray.place_card = real_place
            rt.__dict__.pop("_place_card_soon", None)

        # ── 2026-11-06 晚（用户第四十一轮）：小窗现在是"自己冒出来的"，
        #    所以得管两件事：屏幕上不许叠两张，没人理不许过夜。
        print("【十六】屏幕上同时只留一张卡：不叠、也不放过")
        rt.open_fill_card = lambda d="": (cards.append(d), True)[1]
        rt.notifier = None
        rt._card_opened_at = 0               # 【十五】刚开过一张，把"正在开"的窗口清掉
        tray.find_card_window = lambda *a, **k: 555          # 假装上一张还开着
        ck("有卡开着就先不开第二张",
           rt._remind_once("2026-12-01/missed", "昨天还有几段",
                           "昨天还有几段没记上", "4 段空着", "2026-11-30") is False)
        with open(tray.FILL_MARK, encoding="utf-8") as f:
            ck("也没写「已提醒」（下一分钟还会再来）",
               "2026-12-01/missed" not in f.read())
        tray.find_card_window = lambda *a, **k: None
        ck("卡收掉以后照样能提醒",
           rt._remind_once("2026-12-01/missed", "昨天还有几段",
                           "昨天还有几段没记上", "4 段空着", "2026-11-30") is True)

        print("【十七】自动开出来的卡，没人理会自己收掉")
        closed2 = []
        real_pm2 = tray.user32.PostMessageW
        real_gfw = tray.user32.GetForegroundWindow
        real_watch, real_idle = tray.CARD_WATCH_SEC, tray.CARD_IDLE_MAX_S
        try:
            tray.CARD_WATCH_SEC = 0.01
            tray.CARD_IDLE_MAX_S = 0
            tray.find_card_window = lambda *a, **k: 4321
            tray.user32.PostMessageW = lambda h, m, w, l: (closed2.append((h, m)), 1)[1]
            tray.user32.GetForegroundWindow = lambda: 1111    # 前台是别的窗口
            rt._card_seq = 7
            rt._watch_card(7)
            ck("连续没人碰就自己收掉", closed2 == [(4321, tray.WM_CLOSE)], str(closed2))

            closed2.clear()
            tray.user32.GetForegroundWindow = lambda: 4321    # 他正在填
            rt._card_seq = 8
            th = threading.Thread(target=rt._watch_card, args=(8,), daemon=True)
            th.start()
            threading.Event().wait(0.3)
            ck("正在用就不收", not closed2, str(closed2))
            rt._card_seq = 9          # 换了一张新卡，这只线程该自己退出
            th.join(2)
            ck("换了新卡就退出（不然新卡刚开就被旧计时收掉）", not th.is_alive())
        finally:
            tray.user32.PostMessageW = real_pm2
            tray.user32.GetForegroundWindow = real_gfw
            tray.CARD_WATCH_SEC, tray.CARD_IDLE_MAX_S = real_watch, real_idle

        tray.datetime = real_dt

        # ── 2026-11-06 深夜第四十二轮：还焦点这件事必须真的"还" ────────
        # 用户：「启动时先隐身、摆好位置后再显示，不能直接就放到左下角吗，去网上查」
        # 查完的结论：位置本来就一步到位（独立 profile + --window-position），
        # 隐身既不管位置也挡不住抢焦点。真正要补的是"抢了怎么还" ——
        # 后台进程裸调 SetForegroundWindow 会被前台锁挡掉，得先 AttachThreadInput。
        print("【十八】还焦点：挂输入队列才说得上话，说完要摘下来")
        real_attach = tray.user32.AttachThreadInput
        real_setfg = tray.user32.SetForegroundWindow
        real_getfg2 = tray.user32.GetForegroundWindow
        real_iswin = tray.user32.IsWindow
        real_tid = tray.user32.GetWindowThreadProcessId
        try:
            tray.user32.GetWindowThreadProcessId = lambda h, p: 111    # 前台在 111 号线程
            calls = []
            state = {"fg": 555}          # 开窗前的前台是别人（555），卡片是 999

            def fake_attach(a, b, flag):
                calls.append(("attach" if flag else "detach", a, b))
                return 1
            tray.user32.AttachThreadInput = fake_attach

            def fake_setfg(h):
                calls.append(("setfg", h))
                # 挂了输入队列才"有效"：这里模拟系统行为
                if any(c[0] == "attach" for c in calls):
                    state["fg"] = h
                return 1
            tray.user32.SetForegroundWindow = fake_setfg
            tray.user32.IsWindow = lambda h: bool(h)
            tray.user32.GetForegroundWindow = lambda: state["fg"]

            ck("挂上→设前台→摘下来，一步不落",
               tray.force_foreground(999) is True
               and [c[0] for c in calls] == ["attach", "setfg", "detach"],
               str(calls))
            ck("返回值是「真的成了」，不是「我调过了」",
               tray.force_foreground(999) is True and state["fg"] == 999, str(state))

            # 前台锁死的时候：挂了也没成 —— 必须如实返回 False
            calls.clear()
            state["fg"] = 555
            tray.user32.SetForegroundWindow = lambda h: 0
            ck("没成就是没成，不谎报",
               tray.force_foreground(999) is False, str(state))
            ck("失败也要把输入队列摘下来（不摘，键鼠会串）",
               [c[0] for c in calls][-1] == "detach", str(calls))
            ck("空句柄不瞎折腾", tray.force_foreground(None) is False)
        finally:
            tray.user32.AttachThreadInput = real_attach
            tray.user32.SetForegroundWindow = real_setfg
            tray.user32.GetForegroundWindow = real_getfg2
            tray.user32.IsWindow = real_iswin
            tray.user32.GetWindowThreadProcessId = real_tid

        print("【十九】点「试一下提醒」：Tray 上没有的方法不许直接调")
        # ★ 2026-11-06 深夜的真事：`_wndproc` 里写成了 `self._pick_fill_date()`
        #   和 `self.remind_fill()` —— 这两个方法在 Runtime 上，Tray 上没有。
        #   点下去当场 AttributeError，而这段跑在 ctypes 回调里、托盘是 pythonw
        #   启动的（stderr 是 None），异常被系统悄悄吞掉：屏幕上没反应、
        #   日志一行没有、图标还好端端在托盘里。用户原话就是「点了没反应」。
        try:
            class FakeRT:
                def __init__(self):
                    self.calls = []

                def _pick_fill_date(self):
                    self.calls.append("pick")
                    return "2026-11-05"

                def remind_fill(self, d="", fallback=True, quiet=False):
                    self.calls.append(("remind", d, fallback))
                    return True

            t2 = tray.Tray.__new__(tray.Tray)      # 不建窗口，只要能调用
            t2.rt = FakeRT()
            t2.cfg = {"app_name": "时间日记"}
            t2.taskbar_created = 0
            t2._notify_date = ""
            err = None
            try:
                rc = t2._wndproc(0, 0x0111, tray.ID_TEST_NOTIFY, 0)   # WM_COMMAND
            except Exception as e:
                rc, err = None, e
            ck("点下去不炸（以前这里抛 AttributeError）", err is None, repr(err))
            ck("算出了「要补哪天」", "pick" in t2.rt.calls, str(t2.rt.calls))
            ck("走的是开小窗那条路，不是页面内浮层",
               ("remind", "2026-11-05", False) in t2.rt.calls, str(t2.rt.calls))

            # 万一以后再写错：异常必须落到日志，不能凭空消失
            before2 = 0
            if os.path.isfile(tray.TRAY_LOG):
                with open(tray.TRAY_LOG, encoding="utf-8") as f:
                    before2 = len(f.readlines())

            def kaboom(*a):
                raise RuntimeError("故意炸一下")

            boom = tray.Tray.__new__(tray.Tray)
            boom.taskbar_created = 0
            boom._on_message = kaboom
            rc2 = boom._wndproc(0, 0x0010, 0, 0)      # WM_CLOSE
            with open(tray.TRAY_LOG, encoding="utf-8") as f:
                tail_lines = f.readlines()[before2:]
            ck("窗口过程吞下异常、返回 0（不扔回给 Windows）", rc2 == 0, str(rc2))
            ck("并且把 traceback 写进日志（下次别再说「没反应」）",
               any("故意炸一下" in ln for ln in tail_lines), str(tail_lines))
        finally:
            pass

        print(f"\n=== {OK} 项通过，0 项失败 ===")
    finally:
        tray.find_card_window = real_find_card0    # 还回去，别把全局弄脏
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
