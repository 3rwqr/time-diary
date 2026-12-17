"""搜索页的账（GET /api/span）—— 一段日子里，每个进程各占多久。

跑法：python tests/test_span.py

为什么单给它一支：搜索页上每个方块的大小**完全由这几个数决定**，
错一天就是整张图错，而且错得很"像真的"（用户会以为自己那天就是这样）。

★★ 2026-11-08 数据来源换了，这支测试跟着换（用户原话：「按进程分，短视频就叫
   短视频，单机游戏叫单机游戏，不要按日记上。这里的数据也是从进程时间获取的……
   你的内部应该有一个自己的表，之后日记和这个搜索都是根据这个表进行修饰的」）。
   以前这里核的是「搜索的数 == 日记表格的数」，现在核的是「搜索的数 == 那天的
   原始会话」—— 两张表本来就是分开修饰的，再拿表格当尺子量，量的是错的东西。

真正要守住的事：
  ① 没有记录的日子不许变成一块占位 —— 图上会缺一块，看着像数据丢了；
  ② 名字是**进程本名**（「单机游戏」「短视频」），不是日记那套带动词的说法；
  ③ 同一个 exe 天然一块（旧名字/新名字不影响），不同 exe 不许并 ——
     视频站和 videob 是两个程序，用户要看的就是两块；
  ④ 日记里删行/改时间**不影响**搜索 —— 两层各自修饰，不是漏了；
  ⑤ 手记不画进图，只在 manual 里报总数；
  ⑥ ndays（出现在几天里）要对 —— 整张图只有一层，"连着三天各两小时"和
     "一天猛干六小时"是同样大的两块，唯一的区别就在这个数上。
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store.store as store      # noqa: E402
import ui.dayclock as dayclock   # noqa: E402
import ui.server as server       # noqa: E402

# ★ 名字表用测试自造的假词库，不读本机 names/（那是个人数据，不进仓库）。
#   否则干净的 clone 上 resolve() 查不到条目，整片断言会因为「名字退回 exe 名」而红。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _fixture_names            # noqa: E402
_fixture_names.install()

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


def write_day(dd, day, rows):
    os.makedirs(dd, exist_ok=True)
    with open(os.path.join(dd, f"{day}.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def rec(sid, app, exe, day, s, e, end_day=None):
    """一条原始记录。end_day 给跨午夜的那种（22:00 → 次日 01:00）。"""
    return {"sid": sid, "app": app, "exe": exe, "title": "", "titles": [],
            "start": f"{day}T{s}", "end": f"{end_day or day}T{e}", "last": f"{end_day or day}T{e}",
            "src": "目录"}


def D(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def raw_sec(dd, day, cfg):
    """独立算一遍那天的秒数 —— 不调 sessions，直接从 jsonl 读。

    ★ 这支测试的存在意义就在这：如果拿 sessions 去核 search_span，
      两边错得一样就查不出来（同一个 bug 抄两遍）。这里重写一遍规则：
      按归属日（start 落在 day@day_start → 次日@day_start）取，
      不算 always_on 的那些，end 缺就只算到此刻（真数据里正在跑的那条）。
    """
    t0 = dayclock.bounds(day, cfg)[0]
    t1 = dayclock.bounds(day, cfg)[1]
    now = datetime.now()
    total = 0.0
    for src in (day, dayclock.shift(day, 1)):
        for s in store.read_day(dd, src):
            try:
                st = datetime.fromisoformat(s["start"])
            except (TypeError, ValueError):
                continue
            if not (t0 <= st < t1):
                continue
            en = now
            if s.get("end"):
                try:
                    en = datetime.fromisoformat(s["end"])
                except (TypeError, ValueError):
                    en = now
            en = min(en, t1)
            if en <= st:
                continue
            # always_on 那些是背景，不进图 —— 判据和 server._is_always_on 一致
            hay = f"{server.sessions.program_name(s.get('exe', ''), s.get('app', ''))} {s.get('app', '')}"
            if any(k and k in hay for k in (cfg.get("always_on_apps") or [])):
                continue
            total += (en - st).total_seconds()
    return total


base = server.load_config()
# ★ 基线要干净：别名表是用户随时会改的（config.json 里一行一条），
#   测试要是直接读他现在配的东西，他加一行，下面的期望名字就全变了 ——
#   一片红，但代码没坏。所以基线清空别名，别名行为单独在【九】用临时配置测。
base["app_aliases"] = []
tmp = tempfile.mkdtemp(prefix="td-span-")
EDGE = r"C:\Program Files\Edge\msedge.exe"
BB = r"C:\apps\看视频\videoa.exe"
CLUCK = r"C:\apps\肉鸽游戏\gameb.exe"
OMOFUN = r"C:\apps\看番剧\videob.exe"
W3 = r"C:\apps\单机游戏\gamea.exe"

try:
    write_day(tmp, "2026-11-01", [
        rec("s1", "用Edge上网", EDGE, "2026-11-01", "10:00:00", "11:00:00"),
        rec("s2", "看视频", BB, "2026-11-01", "11:00:00", "11:30:00"),
    ])
    # 11-02 故意不写：那一天没记录
    write_day(tmp, "2026-11-03", [
        rec("s3", "玩单机游戏", W3, "2026-11-03", "21:00:00", "22:00:00"),
    ])

    print("\n【一】三天里只有两天有记录")
    r = server.search_span(dict(base), tmp, D("2026-11-01"), D("2026-11-03"))
    check("有记录的两天，缺的那天不出现", [d["date"] for d in r["days"]],
          ["2026-11-01", "2026-11-03"])
    check("start / end 原样带回", (r["from"], r["to"]), ("2026-11-01", "2026-11-03"))

    print("\n【二】名字是进程本名，不是日记那套说法")
    got = [a["sec"] for a in r["days"][0]["apps"]]
    check("11-01：60 分 + 30 分", sum(got), 90 * 60)
    # 记录里写的是「用Edge上网」「看视频」（词典的口径），图上是「Edge」「视频站」
    check("一天里多的在前，名字用进程本名",
          [a["app"] for a in r["days"][0]["apps"]], ["Edge", "视频站"])
    check("那天的合计算得对", r["days"][0]["total"], 90 * 60)

    print("\n【三】整段：每个进程各自累加")
    # Edge 和单机游戏 都是 3600 秒 —— 平局按名字排（"Edge" 的 E 排在「巫」前面）
    check("三个进程", [a["app"] for a in r["apps"]], ["Edge", "单机游戏", "视频站"])
    check("合计 = 各进程相加", r["total"], sum(a["sec"] for a in r["apps"]))
    check("合计 = 90 分 + 60 分", r["total"], 150 * 60)
    ok("apps 里没有 manual 字段（手记不画进图）",
       all("manual" not in a for a in r["apps"]), r["apps"][:1])
    check("没有手记时 manual 报 0", r["manual"], {"sec": 0, "n": 0, "days": 0})
    check("每个进程都只在一天里出现", [a["ndays"] for a in r["apps"]], [1, 1, 1])

    print("\n【四】手记：不画进图，只在 manual 里报总数")
    os.makedirs(os.path.join(tmp, "edits"), exist_ok=True)
    with open(os.path.join(tmp, "edits", "2026-11-01.json"), "w", encoding="utf-8") as f:
        json.dump({"h1": {"add": 1, "s": "12:00", "e": "12:20", "text": "下楼吃饭"}},
                  f, ensure_ascii=False)
    r2 = server.search_span(dict(base), tmp, D("2026-11-01"), D("2026-11-01"))
    names = [a["app"] for a in r2["apps"]]
    ok("补的手记不出现在图里", "下楼吃饭" not in names, names)
    check("图里只剩程序那两块", names, ["Edge", "视频站"])
    check("手记总秒数 = 20 分", r2["manual"]["sec"], 20 * 60)
    check("手记条数 = 1", r2["manual"]["n"], 1)
    check("摊在 1 天里", r2["manual"]["days"], 1)
    check("合计不含手记（仍是 90 分）", r2["total"], 90 * 60)
    ok("那天仍然算「有记录」", len(r2["days"]) == 1, r2["days"])

    print("\n【五】只有一天：也能查（用户会只想看一天）")
    r3 = server.search_span(dict(base), tmp, D("2026-11-03"), D("2026-11-03"))
    check("一天一块", len(r3["days"]), 1)
    check("那天的合计", r3["total"], 3600)

    print("\n【六】并行记账的日子要被挑出来（图上那天会特别大）")
    # 10-29 那种日子：同时开着的窗口各记一条，原始记录自己互相重叠。
    # 那天真实只经过 3 小时（10:00–13:00），各项却加起来 4 小时 —— 方块图是按各项画的，
    # 所以那一块会画得偏大。这不是画错，但页面得能说一句，
    # 否则用户会以为搜索算错了（"我一天怎么用了 38 小时"）。
    write_day(tmp, "2026-10-05", [
        rec("o1", "用Edge上网", EDGE, "2026-10-05", "10:00:00", "12:00:00"),
        rec("o2", "看视频", BB, "2026-10-05", "11:00:00", "13:00:00"),
    ])
    ro = server.search_span(dict(base), tmp, D("2026-10-05"), D("2026-10-05"))
    check("重叠那天被标出来", ro["overlap"], ["2026-10-05"])
    check("各项相加 4 小时（图上画的就是这个）", ro["total"], 4 * 3600)
    rn = server.search_span(dict(base), tmp, D("2026-11-01"), D("2026-11-01"))
    check("不重叠的日子不进那个名单", rn["overlap"], [])

    print("\n【七】真数据抽查：搜索的数 = 原始记录的数（独立算一遍核）")
    # ★ 不拿日记表格当尺子了 —— 从 2026-11-08 起搜索不再借 build_day，
    #   日记里有合并、手记、删行，两边本来就不该相等。这里直接读 jsonl 重算。
    real = os.path.join(server.ROOT, (base.get("data_dir") or "data"))
    days = sorted(f[:-6] for f in os.listdir(real)
                  if f.startswith("2026-") and f.endswith(".jsonl")) if os.path.isdir(real) else []
    if not days:
        print("  （没有 data/*.jsonl，跳过）")
    else:
        bad = []
        for day in days[-5:]:
            one = server.search_span(dict(base), real, D(day), D(day))
            got_sec = sum(d["total"] for d in one["days"])
            want = raw_sec(real, day, base)
            if abs(got_sec - want) > 3:      # 允许 3 秒（正在跑的那条两边取的"此刻"差几毫秒）
                bad.append((day, got_sec, round(want)))
        check(f"最近 {min(5, len(days))} 天与原始记录一致", bad, [])

    print("\n【八】「出现在几天里」—— 一层图靠它补回「天天干还是集中一天」")
    # 2026-11-08 用户把图改成「整段时间一张图」之后，天框没了：
    # "每天两小时、连着三天" 和 "某一天猛干六小时" 在图上都是同一块 6 小时。
    # ndays 就是把这条区别补回来的地方（悬停时显示"3 天里都有"）。
    tmp2 = tempfile.mkdtemp(prefix="td-span2-")
    try:
        write_day(tmp2, "2026-11-05", [
            rec("e5", "用Edge上网", EDGE, "2026-11-05", "09:00:00", "10:00:00")])
        write_day(tmp2, "2026-11-06", [
            rec("e6", "用Edge上网", EDGE, "2026-11-06", "09:00:00", "10:00:00"),
            rec("w6", "玩单机游戏", W3, "2026-11-06", "20:00:00", "23:00:00")])
        write_day(tmp2, "2026-11-07", [
            rec("e7", "用Edge上网", EDGE, "2026-11-07", "09:00:00", "10:00:00")])
        r8 = server.search_span(dict(base), tmp2, D("2026-11-05"), D("2026-11-07"))
        n8 = {a["app"]: a for a in r8["apps"]}
        check("Edge 三天各 1 小时 → ndays 3", n8.get("Edge", {}).get("ndays"), 3)
        check("单机游戏 只一天 3 小时 → ndays 1", n8.get("单机游戏", {}).get("ndays"), 1)
        check("两者时长相同（都是 3 小时）—— 只靠块大小分不开，所以要看 ndays",
              n8["Edge"]["sec"], n8["单机游戏"]["sec"])
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)

    print("\n【九】按进程分：同一个 exe 天然一块，不同 exe 不合并")
    tmp3 = tempfile.mkdtemp(prefix="td-span3-")
    try:
        # 同一个 exe（gameb.exe），两条记录用了两个历史名字。
        # 以前要别名表才合得上；现在按 exe 归堆，天生一块。
        write_day(tmp3, "2026-11-10", [
            rec("a1", "J 肉鸽游戏", CLUCK, "2026-11-10", "09:00:00", "10:00:00"),
            rec("a2", "玩肉鸽游戏", CLUCK, "2026-11-10", "14:00:00", "15:00:00"),
        ])
        # 两个不同的 exe，记录里的名字都被词典翻成了「看视频」/「看番」。
        # 用户要的是「按进程分」—— 它们是两个程序，就该两块。
        write_day(tmp3, "2026-11-11", [
            rec("b1", "看视频", BB, "2026-11-11", "09:00:00", "10:00:00"),
            rec("b2", "看番", OMOFUN, "2026-11-11", "10:00:00", "11:00:00"),
        ])
        r9 = server.search_span(dict(base), tmp3, D("2026-11-10"), D("2026-11-11"))
        check("旧名字/新名字同属一个 exe → 一块", [a["app"] for a in r9["apps"]],
              ["肉鸽游戏", "番剧站", "视频站"])
        jx = [a for a in r9["apps"] if a["app"] == "肉鸽游戏"][0]
        check("两块合起来 2 小时", jx["sec"], 2 * 3600)
        check("同一天两条不重复算成两天", jx["ndays"], 1)

        # 别名表还留着，但只给「同一个程序的两个 exe」这种真需要人工判断的情况用
        cfg9 = dict(base)
        cfg9["app_aliases"] = ["番剧站 = 看视频", "视频站 = 看视频"]
        r9b = server.search_span(cfg9, tmp3, D("2026-11-10"), D("2026-11-11"))
        vd = [a for a in r9b["apps"] if a["app"] == "看视频"]
        check("写了别名才合并（默认各占一块）", len(vd), 1)
        check("合并后 2 小时", vd[0]["sec"], 2 * 3600)
        check("合计不变（改名不改账）", r9b["total"], r9["total"])
    finally:
        shutil.rmtree(tmp3, ignore_errors=True)

    print("\n【十】日记里删行/改时间，不影响搜索")
    # ★ 这是这次改动的核心取舍，用测试钉住：日记是「我确认过的账」，
    #   搜索是「进程实际记到了什么」。用户删掉一行，意思是这条别算进今天的账，
    #   不代表这台机器没开过这个窗口。
    tmp4 = tempfile.mkdtemp(prefix="td-span4-")
    try:
        write_day(tmp4, "2026-11-20", [
            rec("d1", "用Edge上网", EDGE, "2026-11-20", "09:00:00", "10:00:00"),
            rec("d2", "玩单机游戏", W3, "2026-11-20", "10:00:00", "12:00:00"),
        ])
        before = server.search_span(dict(base), tmp4, D("2026-11-20"), D("2026-11-20"))
        check("删行之前：3 小时", before["total"], 3 * 3600)
        os.makedirs(os.path.join(tmp4, "edits"), exist_ok=True)
        with open(os.path.join(tmp4, "edits", "2026-11-20.json"), "w", encoding="utf-8") as f:
            json.dump({"d1": {"del": 1}}, f, ensure_ascii=False)
        after = server.search_span(dict(base), tmp4, D("2026-11-20"), D("2026-11-20"))
        check("日记里删了那一行，搜索照旧 3 小时", after["total"], 3 * 3600)
        check("两块也都在", [a["app"] for a in after["apps"]], ["单机游戏", "Edge"])
        # ★ 反证：日记那边确实少了一行 —— 不然上面这条断言等于什么都没测
        day_after = server.build_day(dict(base), tmp4, "2026-11-20")
        check("而日记里那一行确实没了", [g["app"] for g in day_after["groups"]], ["玩单机游戏"])
    finally:
        shutil.rmtree(tmp4, ignore_errors=True)

    print("\n【十一】进程本名：表里有就用表，没有就退 exe 文件名")
    from ui import sessions as sess
    check("gamea.exe → 单机游戏", sess.program_name(r"D:\game\W3\gamea.exe", "玩单机游戏"), "单机游戏")
    check("videoapp.exe → 短视频", sess.program_name(r"C:\apps\videoapp\videoapp.exe", "刷短视频"), "短视频")
    check("视频站.exe → 视频站", sess.program_name(r"D:\app\视频站.exe", "看视频"), "视频站")
    check("表里没有的 exe → 文件名（去掉 .exe）",
          sess.program_name(r"D:\App\SomeTool\SomeTool.exe", "用SomeTool"), "SomeTool")
    check("连 exe 都没有 → 退回记录里的名字", sess.program_name("", "手工记的"), "手工记的")

    print("\n【十二】跨午夜的会话：整条给，不裁成半天")
    # 一天从 08:00 算起，22:00 → 次日 01:00 属于同一个「今天」，
    # 而且搜索图回答的是「这段时间时间花在哪」，裁掉两头会让块失真。
    tmp5 = tempfile.mkdtemp(prefix="td-span5-")
    try:
        write_day(tmp5, "2026-11-25", [
            rec("n1", "玩单机游戏", W3, "2026-11-25", "22:00:00", "01:00:00", end_day="2026-11-26"),
        ])
        r12 = server.search_span(dict(base), tmp5, D("2026-11-25"), D("2026-11-25"))
        check("三小时整条都在", r12["total"], 3 * 3600)
        check("那天也只有这一块", [a["app"] for a in r12["apps"]], ["单机游戏"])
        # 只查次日：它属于 11-25，不该跑到 11-26 的账上
        r13 = server.search_span(dict(base), tmp5, D("2026-11-26"), D("2026-11-26"))
        check("只查次日时它不出现（归属日跟着 day_start 走）", r13["days"], [])
    finally:
        shutil.rmtree(tmp5, ignore_errors=True)

    print("\n【十三】别名表写坏了不许让页面挂掉")
    cfg13 = dict(base)
    cfg13["app_aliases"] = ["没有等号", "a=", " = b", "x = x", "  多余空格  =  值  ", "A = B"]
    check("只留下有效的那两条（左右都空 / 两边一样 / 没等号的都跳过）",
          server.app_aliases(cfg13), {"多余空格": "值", "A": "B"})
    check("整张表是空的也不炸", server.app_aliases({"app_aliases": []}), {})
    check("根本没这一项也不炸", server.app_aliases({}), {})

    print("\n【十四】exes：搜索页「按名字找」靠它认账（2026-11-09）")
    # 用户：「搜索一个软件或者进程的名字，比如搜单机游戏……不需要精确搜索，
    # 有字匹配上就行」。页面上比的是**每个程序带着哪些名字**：中文名（单机游戏）
    # 和 exe 键（gamea）。所以 apps 里必须把 exe 键带出去。
    tmp6 = tempfile.mkdtemp(prefix="td-span6-")
    try:
        write_day(tmp6, "2026-11-26", [
            rec("e1", "玩策略游戏", r"C:\apps\策略游戏\GameC Deluxe.exe",
                "2026-11-26", "09:00:00", "10:00:00"),
            # 同一个程序的两个 exe（原版和加强版）在表里指向同一个名字
            rec("e2", "玩策略游戏", r"C:\apps\策略游戏\GameC.exe",
                "2026-11-26", "10:00:00", "10:30:00"),
        ])
        r14 = server.search_span(dict(base), tmp6, D("2026-11-26"), D("2026-11-26"))
        one = r14["apps"][0]
        check("两个 exe 合成一个程序", len(r14["apps"]), 1)
        check("它带着两个 exe 键（按哪个名字都找得到）",
              one["exes"], ["gamec", "gamecdeluxe"])
        check("秒数照加", one["sec"], 90 * 60)
        # 页面拿它和小写化后的输入直接比，所以必须是小写、无分隔符
        ok("exe 键是规范化过的（小写、无空格无 .exe）",
           all(e == e.lower() and "." not in e and " " not in e for e in one["exes"]),
           one["exes"])
    finally:
        shutil.rmtree(tmp6, ignore_errors=True)

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n=== {PASS} 项通过，{FAIL} 项失败 ===")
sys.exit(1 if FAIL else 0)
