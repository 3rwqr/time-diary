# -*- coding: utf-8 -*-
"""前端脚本的「开机自检」：别在顶层把自己绊倒。

    python tests/test_front.py

为什么要有这个测试（2026-11-07，界面白屏过一次）：
    为了做「一天从 08:00 算起」，`app.js` 顶部加了 `todayKey()`，它要读配置里的
    `day_start`，于是写成 `state.cfg.day_start` —— 可它第一次被调用的地方正是
    `const state = { date: todayKey(), ... }` 自己那一行。

        初始化 state → 调 todayKey() → 读 state.cfg → state 还没初始化完 → 炸

    这是 JS 的「暂时性死区」（TDZ），抛的是
    `ReferenceError: Cannot access 'state' before initialization`。
    它发生在**模块顶层**，于是整份 app.js 从那一行就停了：页面上只剩
    index.html 的静态框架（顶栏、左栏），右边一片空白 —— 用户看到的就是"崩了"，
    而 tray.log 里一个字都没有（服务端完全正常，是页面自己停摆了）。

    这种错**语法检查查不出来**（`node --check` 是过的，它是运行期错误），
    只能真跑一遍。所以这里把 app.js 开头到 `const state = {...}` 结束那一段
    截下来丢进 node 执行 —— 顶层必须干干净净，一点副作用都不能有。

测这么几件事：
  一 顶层那一段真能跑通（node 真执行，不是字符串比对）
  二 `todayKey()` 不读 `state`（TDZ 的根，改回去就会被这里抓住）
  三 配置读回来之后会更新起点（`setDayStart` 真的被 loadConfig 调用）
  四 出错时顶上那条红条（白屏事故的善后）
  五 配色只剩「深色 / 浅色 / 时光集」，认不出来的值落到时光集
    （2026-11-07 用户：春庭那一档连代码一起去掉，默认时光集 ——
     删干净以后最容易出的问题不是报错，是**残留**：theme.css 删了配色表、
     但 styles.css 里还留着一批 `[data-theme="garden"]` 规则，
     或者 app.js 还在往卡片里塞草和花瓣，页面看着正常、只是多了些没人管的节点。）
  六 「补完就收了」不许只靠定时器（窗口在后台时浏览器会掐定时器，
     "正在重写日记…"那张卡会一直挂着 —— 2026-11-08 用户报的那次）
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "ui", "static", "app.js")
HTML = os.path.join(ROOT, "ui", "static", "index.html")

OK = 0


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


def head_until_state(src):
    """截出「文件开头 → `const state = {...};` 结束」这一段。

    ★ 不能用"找到 `const state` 那一行就停"：对象字面量跨了好几行，
      截半截会造出语法错误，报出来的错跟要测的事没关系（白查半小时）。
      所以数括号，数到配平为止。
    ★ 也不能直接 `src.index("const state = {")` —— 上面那段注释里就写着
      "`const state = { date: todayKey(), ... }`"，会先撞到注释（第一次跑就
      栽在这儿：截出来的东西里根本没有真声明，node 报 "state is not defined"，
      看着像修失败了，其实是测试自己截错了）。所以按**行首**找。
    """
    m = re.search(r"^const state = \{", src, re.M)
    if not m:
        raise SystemExit("  ✗ 找不到 `const state = {`")
    i = m.start()
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                end = src.index(";", k) + 1
                return src[:end]
    raise SystemExit("  ✗ 找不到 `const state = {...};` 的结尾")


def strip_comments(text):
    """去掉注释，只留能跑的那部分。

    ★ 为什么不直接用 `grep garden`：注释里本来就该提这个名字
      （「老配置里可能还写着 garden，认不出来就落到时光集」），
      那是给下一个人的说明，不是残留。查残留得看**代码里**还有没有人认这个值。
    ★ 不处理 `//` 行尾注释：CSS/JS 里有 `https://`、base64、正则，
      一律当注释砍掉会把正常代码也砍了。这里只需要处理 /* */ 和整行 //。
    """
    out = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"^\s*(//|\*).*$", "", out, flags=re.M)


def main():
    src = open(JS, encoding="utf-8").read()
    head = head_until_state(src)

    print("【一】顶层那一段真能跑起来（node 真执行）")
    node = shutil.which("node")
    if not node:
        # 别人 clone 下来不一定装了 node —— 那就只跳这一项，不算失败。
        # 剩下的两条是纯文本约定，任何机器都能查。
        print("  · 没装 node，跳过真执行（其余检查照跑）")
    else:
        tmp = tempfile.mkdtemp(prefix="front-")
        try:
            f = os.path.join(tmp, "head.mjs")
            # 补一个出口：能跑到这一行，说明顶层没抛异常
            with open(f, "w", encoding="utf-8") as fp:
                fp.write(head + "\nconsole.log('TOP_OK', state.date);\n")
            rep = subprocess.run([node, f], capture_output=True, timeout=30)
            out = (rep.stdout + rep.stderr).decode("utf-8", "replace")
            ck("顶层执行没抛异常", rep.returncode == 0, out[-600:])
            ck("state.date 有值（不是 undefined）", "TOP_OK " in out and
               "TOP_OK undefined" not in out, out[-200:])
            # 撞 TDZ 时 node 的原话，留着当证据
            ck("不是 TDZ 那个错", "before initialization" not in out, out[-300:])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print("【二】todayKey() 不许读 state（TDZ 的根就在这儿）")
    body = head[head.index("const todayKey"):]
    body = body[:body.index("};") + 2]
    ck("todayKey 里没有 state", "state" not in body, body)
    ck("todayKey 用的是模块级 DAY_START_MIN", "DAY_START_MIN" in body, body)
    ck("DAY_START_MIN 是 let（能被配置覆盖）",
       re.search(r"^let DAY_START_MIN\b", head, re.M) is not None)

    print("【三】配置读回来会更新起点")
    ck("有 setDayStart", "const setDayStart" in src)
    cfg = src[src.index("async function loadConfig"):]
    cfg = cfg[:cfg.index("\n}")]
    ck("loadConfig 里调了 setDayStart(state.cfg.day_start)",
       "setDayStart(state.cfg.day_start)" in cfg, cfg[:400])

    print("【四】出错时要有话说，不能只给一片白")
    # 白屏那次，屏幕上只剩静态框架 —— 用户唯一能提供的信息是"崩了"。
    # 兜底脚本要满足三件事：位置够靠前、不依赖别的文件、两句事件都接。
    html = open(HTML, encoding="utf-8").read()
    ck("index.html 里有兜底脚本", "页面出错了" in html)
    ck("它排在第一个外链脚本之前（theme.css / app.js 全挂了也得能说话）",
       html.index("页面出错了") < html.index("<script src="), "兜底被排到后面了")
    ck("接住了 window.onerror", 'addEventListener("error"' in html)
    ck("接住了未处理的 Promise", 'addEventListener("unhandledrejection"' in html)
    ck("整段包在 try 里（它自己不许再抛）", "} catch (e) { /* 这段自己绝不能出事 */ }" in html)

    print("【五】配色只剩深色 / 浅色 / 时光集，认不出来就落到时光集")
    sys.path.insert(0, ROOT)
    import ui.config_schema as schema
    vals = [o["value"] for o in schema.FIELDS_BY_KEY["theme"]["options"]]
    ck("设置页只有三档", vals == ["dark", "light", "photo"], vals)
    ck("garden 已经不是一个合法值",
       schema.validate("theme", "garden")[0] is None)

    # ★ 只查**代码**，不查注释：注释里写着「老配置里可能还写着 garden」
    #   是有用的说明（告诉下一个人为什么要兜底），不该被当成残留。
    #   整段 /* ... */ 去掉，再加整行的 // 和 * 开头行。
    for name, path in (("app.js", JS),
                       ("index.html", HTML),
                       ("theme.css", os.path.join(ROOT, "ui", "static", "theme.css")),
                       ("styles.css", os.path.join(ROOT, "ui", "static", "styles.css"))):
        body = open(path, encoding="utf-8").read()
        code = strip_comments(body)
        ck(f"{name} 里没有 garden 残留", "garden" not in code)
        ck(f"{name} 里没有庭院装饰节点（gd- / rail-bugs）",
           "gd-" not in code and "rail-bugs" not in code)

    # 老配置里写着 "garden" 的人：值认不出来要落到默认的时光集，
    # 不能把一张不存在的配色表交给页面（那样整页没有底色）。
    import ui.server as server
    ck("public_values 把认不出的主题换成时光集",
       server.public_values({"theme": "garden"})["theme"] == "photo")
    ck("认得的主题原样不动（浅色还是浅色）",
       server.public_values({"theme": "light"})["theme"] == "light")
    ck("前端也有一道同样的兜底（THEMES + 落到 photo）",
       'const THEMES = ["dark", "light", "photo"]' in src and
       'if (!THEMES.includes(theme)) theme = "photo";' in src)
    ck("默认配色是时光集（缺配置时也不落到深色）",
       'state.cfg.theme || "photo"' in src)

    print("【六】「补完就收了」这件事不许只靠定时器（2026-11-08）")
    # 用户：「我补完空余时间之后，还是显示这个」—— 面板停在
    # 「正在按补的内容重写日记…」，而日记 33 秒前就写好了。
    # 根子：这张卡的收尾全靠 setTimeout，而**窗口不在前台时浏览器会把定时器掐住**
    # （隐藏页面 1 秒一格，藏久了一分钟一格）。他满屏玩游戏、窗口压在后面，
    # 定时器迟迟不响；切回来看到的就是一张过期没收、还写着"正在…"的卡。
    # 所以三样东西必须在：① 回到前台就按时间戳判断该不该收；
    # ② 那句话有结果就换掉；③ 重写自己有超时，不挂死。
    ck("有 fillSettle：按「画出来多久了」判断，不看定时器到没到",
       "function fillSettle()" in src and "fillDoneAt" in src)
    ck("切回前台（visibilitychange）会收过期的完成卡",
       re.search(r'visibilitychange[\s\S]{0,400}?fillSettle\(\)', src) is not None)
    ck("窗口拿到焦点（focus）也会收", 
       re.search(r'addEventListener\("focus",\s*\(\)\s*=>\s*\{[^}]*fillSettle\(\)', src) is not None)
    ck("每分钟那趟轮询也顺手扫一眼（窗口一直摆着没碰过时靠它）",
       re.search(r'function fillPoll\(\)[\s\S]{0,600}?fillSettle\(\)', src) is not None)
    ck("只收「完成态」，正在填的那张不许碰（回来时他可能还想接着填）",
       re.search(r'function fillSettle\(\)[\s\S]{0,400}?fillMode !== "done"', src) is not None)
    ck("「正在重写日记…」那一行留了引用（有结果才换得掉）",
       "fillHintEl = el(" in src)
    ck("重写有超时，不会永远「正在」",
       "new AbortController()" in src and "ac.abort()" in src)
    ck("写完/写失败都会把这句话换掉或撤掉",
       re.search(r"const say = txt =>[\s\S]{0,200}?fillHintEl\.remove\(\)", src) is not None)

    print("【七】搜索页的骨架（2026-11-08 新增）")
    # 用户：「在左边增加一个新按钮叫搜索，传入开始时间和结束时间，
    # 根据日记上对应的数据展示时长，块的大小跟时间长短有关」。
    # 这一支只查"骨架有没有装全" —— 少一样都不是"图不好看"，是整页没用：
    # 按钮没绑上、组件没加载、切页时没重排，症状全都一样：**点了没反应**。
    html = open(HTML, encoding="utf-8").read()
    ck("左栏有「搜索」这个按钮", 'id="navSearch"' in html)
    ck("页面里有一页叫 page-search", 'id="page-search"' in html)
    ck("两个日期框都在（起、止）", 'id="srchFrom"' in html and 'id="srchTo"' in html)
    ck("有画图的容器和摘要、图例", all(k in html for k in
                                ('id="srchMap"', 'id="srchSum"', 'id="srchLegend"')))
    # ★ 顺序：d3-hierarchy 必须在 app.js 之前。它在后面加载的话，
    #   app.js 跑的时候 window.d3 还是 undefined，整张图直接画不出来。
    ck("d3-hierarchy 排在 app.js 前面",
       html.index("d3-hierarchy.min.js") < html.index('src="/app.js"'), )
    ck("方块图组件是 vendor 进来的（不是自己写的六行布局）",
       os.path.isfile(os.path.join(ROOT, "ui", "static", "vendor", "d3-hierarchy",
                                   "d3-hierarchy.min.js")))
    ck("许可证在（MIT/ISC 要带）",
       os.path.isfile(os.path.join(ROOT, "ui", "static", "vendor", "d3-hierarchy",
                                   "LICENSE.txt")))
    ck("切页时三个按钮各自高亮", 'classList.toggle("active", which === "search")' in src)
    ck("切进搜索页会重排（尺寸变了图才不会缩在左上角）",
       re.search(r'if \(which === "search"\)\s*SearchPage\.onShow\(\)', src) is not None)
    ck("左栏按钮绑了 showPage", 'addEventListener("click", () => showPage("search"))' in src)
    ck("搜索页也归「样式更新自动刷新」管（刷新后还在这一页）",
       'keep.page === "search"' in src)
    # 上下文菜单那套日期选择器是"哪一天"，搜索问的是"一段时间"，
    # 所以顶栏要换一块内容，不能把日期条留在上面。
    ck("搜索页的顶栏把日期条收起来", ".topbar-inner.is-search .datebar { display: none; }" in
       open(os.path.join(ROOT, "ui", "static", "styles.css"), encoding="utf-8").read())

    # 三套配色都得有这三个数，少一套 = 那套主题下块没有底色（透明，图上全是窟窿）
    theme = open(os.path.join(ROOT, "ui", "static", "theme.css"), encoding="utf-8").read()
    for key in ("--tm-l", "--tm-c", "--tm-edge"):
        ck(f"三套主题都定义了 {key}", theme.count(f"{key}:") >= 3, theme.count(f"{key}:"))
    ck("色相不在 CSS 里写死（按程序名算，见 hueOf）",
       "function hueOf(" in src and "--tm-h, 220" in
       open(os.path.join(ROOT, "ui", "static", "styles.css"), encoding="utf-8").read())

    import ui.server as server
    ck("服务端有 search_span", hasattr(server, "search_span"))
    ck("一次最多 400 天（再多页面画不下，也会转半天）",
       "400" in src and "400" in open(os.path.join(ROOT, "ui", "server.py"),
                                      encoding="utf-8").read())

    # ★★ 2026-11-08 用户改的需求：「给出一个时间范围之后，把这个时间内的数据
    #   看成一个整体，不要分每一天，而是只有一个大时间段」。
    #   这一条特别容易被人好心改回去（"按天分框能看出是不是天天干啊"），
    #   所以钉住：hierarchy 的 children 必须直接来自 data.apps。
    ck("方块图只有一层：整段时间一张图，不按天分组",
       "children: kids" in src and "splitApps()" in src
       and "children: data.days.map(" not in src)
    # 太碎的块不单独画：10 分钟以下并成一块「零碎」。
    # 2026-11-08 用户：「有必要全写上去吗」—— 图上那排 0.01、0.02 小时
    # 的块只有几个像素，字画不出来，只是把大块切碎。
    ck("10 分钟以下并成「零碎」，不单独成块", "DUST_SEC = 600" in src)
    ck("「零碎」那一块用中性灰（它不是程序，别和真程序撞色）",
       'if (item.dust)' in src and '"--tm-c", "0.02"' in src)
    css = open(os.path.join(ROOT, "ui", "static", "styles.css"), encoding="utf-8").read()
    ck("天框那套样式没留死代码（.tm-day 规则已删）",
       ".tm-day {" not in css and ".tm-day-cap {" not in css)
    ck("天框的两个配色变量也没留（--tm-day / --tm-day-line）",
       "--tm-day" not in theme)
    # 悬停提示的时长必须从 n.value 取：d3 的 sum 把数存在 value 上，
    # 写成 item.sec 不报错、只是渲染成 "0 秒 · 占 NaN%" —— 截图上看不出来
    # （title 不画在页面上），2026-11-08 实际踩过一次。
    ck("悬停提示的时长取 n.value（d3 存在 value 上，不是 sec）",
       "tipOf(n.data, n.value)" in src)

    print("【七之二】搜索页的第二种看法：按名字（2026-11-09 新增）")
    # 用户：「增加另一种搜索方式，就是搜索一个软件或者进程的名字，比如搜单机游戏，
    # 下面显示的是每一天的时长，哪一天使用时长越大块越大，不需要精确搜索，
    # 有字匹配上就行」。
    ck("工具行有两个看法可以切", 'data-mode="app"' in html and 'data-mode="name"' in html)
    ck("名字输入框在", 'id="srchQ"' in html)
    ck("按名字也能从地址进（?q=单机游戏，收藏和核对截图都要它）", 'q.get("q")' in src)
    ck("边打边画，不用等回车", re.search(
        r'srchQ"\)\.addEventListener\("input"', src) is not None)
    # 匹配要同时看程序名和 exe 键 —— 他可能打「单机游戏」，也可能打「gamea」
    ck("名字能对上就行（双向包含，不是精确相等）",
       "w.includes(k)" in src and "k.includes(w)" in src)
    ck("也能按 exe 名找（单机游戏 ↔ gamea）", "a.exes" in src)
    # 一天一块：children 来自 matchDays 的结果，不是 apps
    ck("按名字时一块 = 一天", "matchDays(names)" in src and "label: dayShort(r.date)" in src)
    # ★ 图例那一格不能用 display:none 收掉：它是栅格的第 3 行，
    #   元素不参与布局之后地图会掉进 auto 那一行、高度算成 0，整张图看不见
    #   （2026-11-09 实测：截图里只剩背景照片，DOM 里块都在、位置尺寸也对）。
    ck("按名字时图例是收高度，不是 display:none",
       "is-gone" in src and ".srch-legend.is-gone" in css)
    # 一张图只有一个颜色时，相邻两块得靠亮度差分开，不然连成一整片
    ck("同色的相邻块错开亮度（不然几十块连成一片）",
       "--tm-shade" in src and "var(--tm-shade, 0)" in css)
    ck("错开是加在主题的 --tm-l 上（三套主题底色差得远，不能写死亮度）",
       "calc(var(--tm-l) + var(--tm-shade, 0))" in css)
    # hueOf 以前直接读 name.length：块结构换了之后传进来是 undefined，
    # 报错被 run 的 catch 吃成一句"没查到"，看着像接口坏了
    ck("hueOf 收到 undefined 不会炸",
       re.search(r"function hueOf\(name\)\s*\{[\s\S]{0,200}?String\(name == null", src)
       is not None)

    print(f"\n=== {OK} 项通过，0 项失败 ===")

if __name__ == "__main__":
    sys.exit(main())
