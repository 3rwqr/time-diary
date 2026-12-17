"""每天一篇日记：拆回信、拼素材、存、探网络、调接口、定时。

跑法：python tests/test_diary.py

★ 这个测试**不联网、不花钱**：模型接口用本机一个假的 HTTP 服务顶着
  （同一个 /chat/completions 形状），所以"key 不对""模型回空"这些分支
  都能真跑一遍，而不是靠读代码相信它。
"""

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.diary as diary          # noqa: E402
import ui.server as server        # noqa: E402

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}\n      得到 {got!r}\n      应为 {want!r}")


def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {extra}")


def has(name, needle, hay):
    ok(name, needle in hay, f"（没找到 {needle!r}；实际：{hay[:120]!r}）")


print("\n【一】模型回的话 → 标题 + 正文")
for raw, want_t, want_b in [
    ("标题：修了一天的脚本\n\n今天一整天都在改那个采集器。", "修了一天的脚本",
     "今天一整天都在改那个采集器。"),
    ("**标题：** 修脚本\n\n正文第一段。", "修脚本", "正文第一段。"),
    ("# 修了一天的脚本\n\n正文。", "修了一天的脚本", "正文。"),
    ("今天没有标题，直接就是正文。", "", "今天没有标题，直接就是正文。"),
    ("```\n标题：夜里\n\n正文。\n```", "夜里", "正文。"),
    ("", "", ""),
    # 冒号后面什么都没写：那一行整行丢掉，不能把「标题：」留在正文第一行
    ("标题：\n\n正文。", "", "正文。"),
]:
    t, b = diary.parse_reply(raw)
    check(f"{raw[:14]!r}… 标题", t, want_t)
    check(f"{raw[:14]!r}… 正文", b, want_b)

t, b = diary.parse_reply("标题：太长了太长了太长了太长了太长了太长了\n\n正文。")
ok("标题超过 24 字截断", len(t) <= diary.MAX_TITLE, f"实际 {len(t)} 字")
t, b = diary.parse_reply("正文。" + "字" * 3000)
ok("正文超过 1200 字截断", len(b) <= diary.MAX_CHARS, f"实际 {len(b)} 字")
t, b = diary.parse_reply("标题：a\n\n一\n\n\n\n二")
check("三个以上空行压成两行", b, "一\n\n二")

print("\n【二】素材：把表格说成一行行话")
day = {
    "date": "2026-11-02",
    "total": 7 * 3600 + 12 * 60,
    "rows": [
        {"start": "08:32", "end": "09:10", "sec": 38 * 60, "app": "在视频网站看视频",
         "detail": "", "joiner": ""},
        {"start": "09:10", "end": None, "sec": 60, "app": "Visual Studio Code",
         "detail": "server.py", "joiner": "，", "ongoing": True},
        {"start": "13:00", "end": "14:00", "sec": 3600, "app": "刷短视频",
         "detail": "", "joiner": "", "note": "其实在等外卖"},
    ],
    "allday": [{"app": "微信"}, {"app": "微信"}, {"app": "QQ"}],
    "summary": "把日记接口写完了",
}
msgs = diary.build_messages(day)
sys_prompt, user_prompt = msgs[0]["content"], msgs[1]["content"]

ok("两条消息（system + user）", len(msgs) == 2 and msgs[0]["role"] == "system"
   and msgs[1]["role"] == "user")
has("提示词里有第一人称要求", "第一人称", sys_prompt)
has("提示词里有字数范围", "200 到 400 字", sys_prompt)
has("提示词里有「绝不编」", "看不出来就不写，绝不编", sys_prompt)
has("提示词里有输出格式", "第一行：标题：", sys_prompt)
has("素材：日期 + 周几（2026-11-02 是周一）", "2026年11月2日，周一", user_prompt)
has("素材：合计", "7 小时 12 分", user_prompt)
has("素材：一行是「起止（时长）内容」", "08:32–09:10（38 分）在视频网站看视频", user_prompt)
has("素材：改过的那一句直接用它", "其实在等外卖", user_prompt)
ok("素材：改过的那一行不再念程序名", "刷短视频" not in user_prompt, user_prompt)
has("素材：进行中的那条说清楚", "09:10 起（还在进行）", user_prompt)
has("素材：程序名 + 连接词 + 内容", "Visual Studio Code，server.py", user_prompt)
has("素材：全天挂着的去重", "一直开着的程序：微信、QQ", user_prompt)
has("素材：我写的那一句", "我自己写的一句总结：把日记接口写完了", user_prompt)
ok("素材：不给模型看 exe 路径", "exe" not in user_prompt and ".exe" not in user_prompt)

empty = diary.build_messages({"date": "2026-11-02", "rows": [], "total": 0})
has("空的一天也有一句兜底", "这一天没有留下任何记录", empty[1]["content"])
ok("日期写坏了不至于炸",
   diary.build_messages({"date": "xx", "rows": [], "total": 0})[1]["content"].startswith("日期：xx"))

print("\n【三】存 / 读")
tmp = tempfile.mkdtemp(prefix="diarytest-")
try:
    rec = {"date": "2026-11-02", "title": "标题", "text": "正文。",
           "at": "2026-11-03 00:05", "model": "m", "src": "auto", "partial": False}
    diary.save(tmp, "2026-11-02", rec)
    got = diary.load(tmp, "2026-11-02")
    check("存进去读出来一样", (got["title"], got["text"], got["src"]),
          ("标题", "正文。", "auto"))
    ok("文件落在 data/diary/<日期>.json",
       os.path.isfile(os.path.join(tmp, "diary", "2026-11-02.json")))
    check("没有的那天返回 None", diary.load(tmp, "2026-11-09"), None)

    with open(os.path.join(tmp, "diary", "2026-11-03.json"), "w", encoding="utf-8") as f:
        f.write("{坏掉的 json")
    check("坏文件当没有", diary.load(tmp, "2026-11-03"), None)

    diary.save(tmp, "2026-11-04", dict(rec, date="2026-11-04", text="   ", src="hack"))
    check("正文是空的当没有", diary.load(tmp, "2026-11-04"), None)

    diary.save(tmp, "2026-11-05", dict(rec, date="2026-11-05", src="hack"))
    check("src 认不出的一律当手动", diary.load(tmp, "2026-11-05")["src"], "manual")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【四】有没有网")
srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen(1)
port = srv.getsockname()[1]
r = diary.net_check(f"http://127.0.0.1:{port}", timeout=1.0)
ok("本机开着的端口 → 有网", r["ok"], r)
ok("有网时给回耗时", r["ms"] >= 0)

srv.close()
time.sleep(0.05)
r = diary.net_check(f"http://127.0.0.1:{port}", timeout=1.0)
ok("端口关掉 → 没网", not r["ok"], r)
ok("没网时说清楚是连不上哪台", "连不上" in r["error"], r)

r = diary.net_check("不是地址", timeout=0.5)
ok("地址写坏了不炸，只是说不对", (not r["ok"]) and r["error"], r)
r = diary.net_check("https://api.deepseek.com", timeout=1.0)
ok("真实域名这一项只检查返回值形状", isinstance(r["ok"], bool) and "host" in r,
   "（离线跑也不该报错）")

print("\n【五】调接口（对着本机的假服务）")


class FakeLLM(BaseHTTPRequestHandler):
    """一个最小的 OpenAI 兼容接口。行为由类属性决定，测试里现场改。"""
    mode = "ok"          # ok / 401 / empty / html
    seen = {}

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode("utf-8")
        FakeLLM.seen = {"path": self.path, "auth": self.headers.get("Authorization"),
                        "body": json.loads(body)}
        if FakeLLM.mode == "401":
            out = json.dumps({"error": {"message": "Authentication Fails"}}).encode()
            self.send_response(401)
        elif FakeLLM.mode == "html":
            out = b"<html>oops</html>"
            self.send_response(200)
        else:
            content = "" if FakeLLM.mode == "empty" else "标题：夜里的两小时\n\n今晚把日记写完了。"
            out = json.dumps({"choices": [{"message": {"content": content}}],
                              "usage": {"total_tokens": 1234}}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
fp = fake.server_address[1]
threading.Thread(target=fake.serve_forever, daemon=True).start()

msgs = [{"role": "user", "content": "hi"}]
for base, want in [
    (f"http://127.0.0.1:{fp}", "/chat/completions"),
    (f"http://127.0.0.1:{fp}/", "/chat/completions"),
    (f"http://127.0.0.1:{fp}/v1", "/v1/chat/completions"),
    (f"http://127.0.0.1:{fp}/v1/chat/completions", "/v1/chat/completions"),
]:
    diary.call_llm(base, "sk-test", "m1", msgs, timeout=5)
    check(f"地址 {base.split(str(fp))[1] or '/'} → 拼出来的路径", FakeLLM.seen["path"], want)
    check("带上 Authorization", FakeLLM.seen["auth"], "Bearer sk-test")
    check("model 原样发过去", FakeLLM.seen["body"]["model"], "m1")
    ok("不是流式（stream=False）", FakeLLM.seen["body"]["stream"] is False)

FakeLLM.mode = "ok"
res = diary.call_llm(f"http://127.0.0.1:{fp}", "k", "m", msgs, timeout=5)
check("拿到正文", res["content"].split("\n")[0], "标题：夜里的两小时")
check("拿到 token 数", res["tokens"], 1234)

FakeLLM.mode = "401"
try:
    diary.call_llm(f"http://127.0.0.1:{fp}", "bad", "m", msgs, timeout=5)
    ok("401 应该报错", False)
except RuntimeError as e:
    has("401 → 说 Key 不对", "Key 不对", str(e))

FakeLLM.mode = "empty"
try:
    diary.call_llm(f"http://127.0.0.1:{fp}", "k", "m", msgs, timeout=5)
    ok("空正文应该报错", False)
except RuntimeError as e:
    has("空正文 → 提示换模型", "没给正文", str(e))

FakeLLM.mode = "html"
try:
    diary.call_llm(f"http://127.0.0.1:{fp}", "k", "m", msgs, timeout=5)
    ok("非 JSON 应该报错", False)
except RuntimeError as e:
    has("非 JSON → 说格式不对", "不是预期格式", str(e))

for kw, msg in [({"api_key": ""}, "还没填 API Key"),
                ({"model": ""}, "还没填模型名"),
                ({"base_url": ""}, "还没填接口地址")]:
    args = {"base_url": "http://x", "api_key": "k", "model": "m"}
    args.update(kw)
    try:
        diary.call_llm(args["base_url"], args["api_key"], args["model"], msgs, timeout=1)
        ok(f"{kw} 应该报错", False)
    except RuntimeError as e:
        has(f"{kw} → 报清楚", msg, str(e))

fake.shutdown()

print("\n【六】整条路：真数据 + 假接口 → 落盘一篇")
tmp = tempfile.mkdtemp(prefix="diarygen-")
try:
    # 造一天的记录：两段，中间隔了一会儿
    os.makedirs(tmp, exist_ok=True)
    rows = [
        {"sid": "aaa", "exe": "C:\\x\\browser.exe", "app": "浏览器",
         "title": "某个视频", "titles": ["某个视频"],
         "start": "2026-11-01T09:00:00", "end": "2026-11-01T10:00:00"},
        {"sid": "bbb", "exe": "C:\\x\\code.exe", "app": "Visual Studio Code",
         "title": "server.py", "titles": ["server.py"],
         "start": "2026-11-01T10:30:00", "end": "2026-11-01T11:00:00"},
    ]
    with open(os.path.join(tmp, "2026-11-01.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    fake2 = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    FakeLLM.mode = "ok"
    threading.Thread(target=fake2.serve_forever, daemon=True).start()
    cfg = {"data_dir": tmp, "diary_api_base": f"http://127.0.0.1:{fake2.server_address[1]}",
           "diary_api_key": "sk-test", "diary_model": "m", "always_on_apps": [],
           # ★ 走模型这一档（2026-11-02 加了规则引擎，默认是规则，这里必须显式打开）
           "diary_use_llm": True,
           "merge_gap_sec": 300, "focus_sec": 900}

    rec = server.generate_diary(cfg, tmp, "2026-11-01", src="manual")
    check("标题写进文件", rec["title"], "夜里的两小时")
    check("正文写进文件", rec["text"], "今晚把日记写完了。")
    check("来源是手动", rec["src"], "manual")
    check("过去的日期不算「没过完」", rec["partial"], False)
    ok("素材里真的发了这一天的两行",
       "09:00–10:00" in FakeLLM.seen["body"]["messages"][1]["content"])
    ok("文件落在 <data>/diary/2026-11-01.json",
       os.path.isfile(os.path.join(tmp, "diary", "2026-11-01.json")))

    # 同一天=今天时，partial 必须是 True（否则凌晨不会重写）
    today = datetime.now().strftime("%Y-%m-%d")
    with open(os.path.join(tmp, f"{today}.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(dict(rows[0], start=f"{today}T09:00:00",
                                end=f"{today}T09:30:00"), ensure_ascii=False) + "\n")
    rec2 = server.generate_diary(cfg, tmp, today, src="manual")
    check("写的是今天 → 标记「没过完」", rec2["partial"], True)

    # 空的一天：不浪费一次调用
    try:
        server.generate_diary(cfg, tmp, "2026-10-20")
        ok("空的一天应该拒绝", False)
    except RuntimeError as e:
        has("空的一天 → 说没记录", "没有记录", str(e))
    fake2.shutdown()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【七】凌晨那一次：什么时候写、什么时候跳过")
tmp = tempfile.mkdtemp(prefix="diarytick-")
real_load, real_gen = server.load_config, server.generate_diary
calls = []


def fake_gen(cfg, data_dir, date, src="manual"):
    calls.append((date, src))
    r = {"date": date, "title": "t", "text": "正文。", "at": "x",
         "model": "m", "src": src, "partial": False}
    diary.save(data_dir, date, r)
    return r


server.load_config = lambda: {"data_dir": tmp, "diary_auto": True,
                              "diary_api_key": "sk", "diary_api_base": "http://127.0.0.1:1"}
server.generate_diary = fake_gen
try:
    # ★ 2026-12-10 改：写日记的时机从「凌晨 00:05 写昨天」改成
    #   「这一天真正结束（day_start，默认 08:00）之后才写」。
    #   原来 00:05 写的那篇缺了零点后那一两个小时，却已经标成完整、
    #   永远不会再补（实测 20 篇全部少报，平均 1.25 小时）。
    calls.clear()
    server.diary_tick(datetime(2026, 11, 2, 0, 6))
    check("00:06 不会写 11-01（这一天要到 08:00 才结束）",
          "2026-11-01" in [c[0] for c in calls], False)

    calls.clear()
    now = datetime(2026, 11, 2, 8, 6)
    check("08:06 → 这一天过完了，写", server.diary_tick(now), "ok")
    check("写的是刚结束的 11-01", calls[-1][0], "2026-11-01")
    check("来源标成自动", calls[-1][1], "auto")

    calls.clear()
    check("已经写好了 → 不重复写", server.diary_tick(now), "done")
    check("确实没有再调一次", calls, [])

    # 下午 3 点手动写的「今天」→ 第二天它过完了，要重写成完整的一篇
    diary.save(tmp, "2026-11-02", {"date": "2026-11-02", "title": "半截", "text": "写到这里。",
                                   "at": "2026-11-02 15:00", "model": "m",
                                   "src": "manual", "partial": True})
    check("昨天那篇是「没过完」的 → 重写", server.diary_tick(datetime(2026, 11, 3, 8, 6)), "ok")
    check("重写的还是那一天", calls[-1][0], "2026-11-02")

    # ★ 2026-11-03 加：他手改过的那一篇，凌晨不许重写。
    #   "partial"（没过完）是机器自己的标记；他既然动手改了字，就该停手 ——
    #   不然他晚上改的那几句，第二天 0 点被悄悄盖掉，连个提示都没有。
    diary.save(tmp, "2026-11-01", {"date": "2026-11-01", "title": "我改过的",
                                   "text": "我改的字。", "at": "2026-11-01 22:00",
                                   "model": "m", "src": "auto", "partial": True,
                                   "edited": True, "edited_at": "2026-11-01 23:00"})
    calls.clear()
    check("昨天那篇是我手改的 → 不重写", server.diary_tick(now), "done")
    check("确实没有再调一次", calls, [])

    server.load_config = lambda: {"data_dir": tmp, "diary_auto": False,
                                  "diary_api_key": "sk"}
    check("总开关关掉 → 不写", server.diary_tick(now), "off")

    # 没填 Key：模型档要拦住（不然点下去白等），规则档照写（它本来就不用 Key）
    server.load_config = lambda: {"data_dir": tmp, "diary_auto": True,
                                  "diary_api_key": "", "diary_use_llm": True}
    check("调模型但没填 Key → 不写（也不报错）", server.diary_tick(now), "nokey")
    server.load_config = lambda: {"data_dir": tmp, "diary_auto": True,
                                  "diary_api_key": "", "diary_use_llm": False}
    check("规则档没 Key 也照写（这就是默认配置下每天真有一篇的原因）",
          server.diary_tick(now) in ("ok", "done"), True)

    # 失败一次之后半小时内不再试：没网时不能每分钟打一次接口
    server.load_config = lambda: {"data_dir": tmp, "diary_auto": True, "diary_api_key": "sk"}
    server.DIARY_RETRY["2026-11-04"] = time.time()
    check("刚失败过 → 先等着", server.diary_tick(datetime(2026, 11, 5, 8, 6)), "wait")
    server.DIARY_RETRY.clear()

    def boom(*a, **k):
        raise RuntimeError("没网")
    server.generate_diary = boom
    check("写失败 → 记下来、不抛出去", server.diary_tick(datetime(2026, 11, 6, 8, 6)), "fail")
    ok("失败也进了待重试表", "2026-11-05" in server.DIARY_RETRY)
finally:
    server.load_config, server.generate_diary = real_load, real_gen
    server.DIARY_RETRY.clear()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【八】服务端返回的形状")
tmp = tempfile.mkdtemp(prefix="diaryhint-")
try:
    # ★ 用软件自己的「今天」，不是日历上的今天（2026-11-08 修）：
    #   一天从 day_start（默认 08:00）算起，凌晨 00:46 打开时"今天"还是昨天那一页。
    #   拿 datetime.now() 当今天，这个用例在 00:00–08:00 之间必红 ——
    #   而 prev_diary_hint 第一句就是 `date != dayclock.today()`，直接返回空。
    today = server.dayclock.today(server.load_config())
    y = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    check("今天没有日记时，也不给昨天下过的提示（昨天没写）",
          server.prev_diary_hint(tmp, today), {})
    diary.save(tmp, y, {"date": y, "title": "昨天那篇", "text": "正文。",
                        "at": "x", "model": "m", "src": "auto", "partial": False})
    h = server.prev_diary_hint(tmp, today)
    check("昨天写好了 → 给一条能过去的提示", h.get("date"), y)
    check("提示里带标题", h.get("title"), "昨天那篇")
    check("翻到别的日子就不给提示", server.prev_diary_hint(tmp, y), {})
    diary.save(tmp, today, {"date": today, "title": "今天", "text": "正文。",
                            "at": "x", "model": "m", "src": "manual", "partial": True})
    check("今天自己写过了就不再提示昨天", server.prev_diary_hint(tmp, today), {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【九】手改正文（2026-11-03 加：日记可以点开自己改）")
tmp = tempfile.mkdtemp(prefix="diaryedit-")
try:
    # clean_text：界面上那篇文章 → 文件里那串正文。一个换行一段。
    check("一个换行一段", diary.clean_text("第一段\n第二段"), "第一段\n第二段")
    check("空行丢掉（段落之间空几行都是同一件事）",
          diary.clean_text("第一段\n\n\n第二段"), "第一段\n第二段")
    check("Windows 的 \\r\\n 也认", diary.clean_text("甲\r\n乙"), "甲\n乙")
    check("行内多打的空格压成一个", diary.clean_text("甲    乙"), "甲 乙")
    check("首尾空白去掉", diary.clean_text("  甲  "), "甲")
    check("全是空白 → 空串（这种不给存）", diary.clean_text(" \n\t\n　 "), "")
    ok("超过 1200 字截断", len(diary.clean_text("字" * 1500)) <= diary.MAX_CHARS)

    # 存一份"他改过的"，读回来要认得那两个标记
    diary.save(tmp, "2026-11-06", {
        "date": "2026-11-06", "title": "标题", "text": "我改的。\n第二段。",
        "at": "2026-11-06 20:00", "model": "本机规则", "engine": "rule",
        "src": "auto", "variant": 0, "partial": False,
        "edited": True, "edited_at": "2026-11-06 23:40"})
    got = diary.load(tmp, "2026-11-06")
    check("读回来是改过的那一版", got["text"], "我改的。\n第二段。")
    check("记得「我改过」", got["edited"], True)
    check("记得是什么时候改的", got["edited_at"], "2026-11-06 23:40")
    check("来历没被改掉（还是本机规则拼的）", got["engine"], "rule")

    diary.save(tmp, "2026-11-07", {"date": "2026-11-07", "title": "", "text": "机器写的。",
                                   "at": "x", "model": "", "src": "auto"})
    old = diary.load(tmp, "2026-11-07")
    check("没改过的老文件 → edited 是 False（不是缺字段）", old["edited"], False)
    check("没改过时 edited_at 是空串", old["edited_at"], "")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n【十】存正文：字没变就不算「我改过」（2026-11-03 凌晨修）")
# 这一段为什么要起个真服务：
#   日记的段落是 <p>，浏览器取回来的 innerText 会在每个 </p> 后面补一个空行
#   （116 字取回来变 118 字）。前端要是拿它直接和原文比，"点开又点掉"就会被
#   当成改过 → 存一次 → 打上 edited → 凌晨那趟从此不再重写这一篇。
#   这个坑先在界面上踩到（data/diary/2026-11-02.json 被打上了 edited），
#   所以前端洗干净再比、服务端也再拦一道 —— 这里测的是服务端那一道。
tmp = tempfile.mkdtemp(prefix="diarysave-")
real_load3 = server.load_config


class Quiet(server.Handler):
    """测试时别往终端刷访问日志。"""

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
threading.Thread(target=srv.serve_forever, daemon=True).start()
save_url = f"http://127.0.0.1:{srv.server_address[1]}/api/diary"


def post_save(date, text):
    body = json.dumps({"date": date, "op": "save", "text": text}).encode("utf-8")
    req = urllib.request.Request(save_url, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


server.load_config = lambda: {"data_dir": tmp}
try:
    p = diary.path(tmp, "2026-11-08")
    diary.save(tmp, "2026-11-08", {"date": "2026-11-08", "title": "机器写的",
                                   "text": "第一段。\n第二段。", "at": "2026-11-08 00:05",
                                   "model": "本机规则", "engine": "rule",
                                   "src": "auto", "variant": 0, "partial": False})

    code, out = post_save("2026-11-08", "第一段。\n第二段。")
    check("内容一字未变 → 照样回 ok", (code, out.get("ok")), (200, True))
    check("但不打「我改过」", out["diary"]["edited"], False)
    check("edited_at 还是空的", out["diary"]["edited_at"], "")
    check("文件里也没有那两个标记", sorted(json.load(open(p, encoding="utf-8"))),
          ["at", "date", "engine", "model", "partial", "src", "text", "title", "variant"])

    code, out = post_save("2026-11-08", "第一段。\n改过的第二段。")
    first_at = out["diary"]["edited_at"]
    check("真改了 → 打上「我改过」", out["diary"]["edited"], True)
    ok("记下了改的时间", bool(first_at))
    check("正文换成他写的", out["diary"]["text"], "第一段。\n改过的第二段。")

    code, out = post_save("2026-11-08", "第一段。\n\n\n改过的第二段。")
    check("只多敲两个空行 → 算没改（时间还是上一次的）", out["diary"]["edited_at"], first_at)

    code, out = post_save("2026-11-08", " \n\t\n　 ")
    check("全空白 → 400 拒收", code, 400)
    check("拒收时说人话", out.get("error"), "正文是空的，写点什么再存")
    check("拒收之后正文没被清空", diary.load(tmp, "2026-11-08")["text"], "第一段。\n改过的第二段。")
finally:
    server.load_config = real_load3
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("全部通过" if not FAIL else f"有 {FAIL} 项没过") + f"（共 {PASS + FAIL} 项）")
sys.exit(0 if not FAIL else 1)
