"""设置项的唯一数据源。

这里描述「有哪些设置、什么类型、能取什么值、什么时候生效」。
三处都从这里读，谁都不许再写死：

    ui/server.py                 做校验（越界的值不收）
    ui/static/components/settings.js   按 type 自动选控件
    config/config.json           被读写的实体

加一项设置 = 在这里加一条 → 界面自动出现，校验自动生效。前端一行不用改。

字段说明
    key       config.json 里的键名
    type      enum / number / bool / tags / text / time / secret / readonly
    apply     instant = 改完立刻生效；restart = 要重启程序（采集器启动时读一次配置）
    label     这一项叫什么（行首那几个字）
    short     ★ 一句话，就印在标题下面。必须能在一行半里说完，不写第二件事
    hint      详细说明，点标题旁边的「?」才展开。可以讲后果、默认值、坑
    options   type=enum 时的可选项
    min/max/step   type=number 时的范围和步长
    unit      数字后面的单位字
    fmt       number 的展示格式：duration = 顺便折成「x 分钟」
    zero_label  填 0 时那句话怎么念（「已关闭」「不合并」）

★ 为什么一句话和详细说明要分开（2026-11-05 用户：设置页「解释也乱」）：
   原来每一项底下都压着三五行字，一屏只能看三四项，扫一遍找不到要改的那个。
   现在默认只露一句话，讲清「这一项管什么」；后果、默认值、什么时候该调，
   收进「?」后面。想全看的人按页面右上角的「展开全部说明」。

为什么段和卡片分开：同一个段的项可以来自几张不同卡片（比如「立即生效」段里
既有外观也有数据），而一张卡片里的项不该横跨两段 —— 那会让用户不知道
"这张卡到底要不要重启"。所以分组时以卡片为最小单位，卡片整张归一个段。
"""

# 两段。这个顺序就是页面上的顺序：先轻的、无风险的，再是有代价的。
SECTIONS = [
    {
        "id": "instant",
        "title": "改完立刻生效",
        "hint": "点一下就看到变化，不用重启",
    },
    {
        "id": "restart",
        "title": "改完要重启",
        "hint": "采集器开工时只读一次配置。改这里的项，按右边按钮才生效",
        # 按钮文案放这里，前端照着渲染，别在 JS 里再写一遍中文
        "action": {
            "label": "保存并重启",
            "busy": "正在重启…",
            "done": "已重启",
            "failed": "重启失败",
            "note": "约 2 秒；正在计时的程序会重新计时",
            "pending": "项改动还没生效",
        },
    },
]

# 卡片的顺序 = 用户用到它们的频率：先长相，再分堆，再看今天补没补，最后才是
# 一年也未必动一次的日记接口和数据目录。
GROUPS = [
    {
        "id": "appearance",
        "icon": "sun",
        "title": "外观",
        "section": "instant",
        "hint": "只改长相，不动记录",
    },
    {
        "id": "classify",
        "icon": "layers",
        "title": "归类",
        "section": "instant",
        "hint": "怎么把记录分堆",
    },
    {
        "id": "fill",
        "icon": "clock",
        "title": "补全提醒",
        "section": "instant",
        "hint": "晚上提醒你把没记上的补一句",
    },
    {
        "id": "diary",
        "icon": "book",
        "title": "日记",
        "section": "instant",
        "hint": "每天自动写一篇",
    },
    {
        "id": "data",
        "icon": "database",
        "title": "数据",
        "section": "instant",
        "hint": "想搬走或者备份",
    },
    {
        "id": "record",
        "icon": "gauge",
        "title": "记录规则",
        "section": "restart",
        "hint": "什么算值得记一笔",
    },
    {
        "id": "filter",
        "icon": "list",
        "title": "过滤",
        "section": "restart",
        "hint": "两道筛子，先按程序，再按标题",
    },
]

FIELDS = [
    # ---------------- 外观 ----------------
    {
        "key": "theme",
        "group": "appearance",
        "label": "配色",
        "short": "换一个看着舒服的样子",
        "hint": "深色适合晚上，浅色适合白天和投屏。"
                "时光集（默认）把一天分成九段，每段一张天空图，"
                "整页背景跟着打开的时间自己换。",
        "type": "enum",
        "options": [
            {"value": "dark", "label": "深色", "icon": "moon"},
            {"value": "light", "label": "浅色", "icon": "sun"},
            {"value": "photo", "label": "时光集", "icon": "layers"},
        ],
        "apply": "instant",
    },
    {
        "key": "app_name",
        "group": "appearance",
        "label": "软件名称",
        "short": "窗口标题和托盘上显示的名字",
        "hint": "改完窗口标题马上变，右下角托盘上的名字两秒内跟上。",
        "type": "text",
        "max_len": 20,
        "apply": "instant",
    },

    # ---------------- 归类 ----------------
    {
        "key": "app_aliases",
        "group": "classify",
        "label": "合并进程",
        "short": "一般留空，同一个软件装了两个 exe 想算一块时才用",
        "hint": "搜索页按**进程**分：一个程序一块，名字取自 names/programs.json（「软件 A」"
                "「软件 B」「软件 C」），同一个 exe 的历史旧名字也天然合成一块，不用配这里。"
                "这张表只解决一种情况：同一个软件装了两个 exe（比如「软件A.exe」和"
                "「软件B.exe」），你想把它们算成一块。一行写「进程名 = 想显示的名字」，"
                "两个不同的名字右边写成同一个，它们就合并。"
                "只影响搜索页的方块图，不改表格里怎么写、也不改任何一条记录。"
                "写完切回搜索页再查一次就生效，不用重启。",
        "type": "tags",
        "max_items": 80,
        "max_len": 60,
        "apply": "instant",
    },
    {
        "key": "always_on_apps",
        "group": "classify",
        "label": "常驻类程序",
        "short": "单独归到「全天挂着」，不占表格行",
        "hint": "软件 A、软件 B 这类一直挂着的程序放这里。它们不参与表格的时段划分，"
                "只在记录页最下面「全天挂着」那一段列一排。",
        "type": "tags",
        "max_items": 30,
        "max_len": 40,
        "apply": "instant",
    },
    {
        "key": "min_row_sec",
        "group": "classify",
        "label": "最短写成一行",
        "short": "一个程序累计待够这么久，才在表格上占一行",
        "hint": "举例：① 14:00–14:02 用软件 A（2 分钟）　② 14:03–14:05 用软件 B\n"
                "③ 14:06–14:36 用软件 A（30 分钟）\n"
                "假设这一项设成 15 分钟 → 软件 A 的两段加起来 32 分钟，够长，"
                "写成一条「14:00–14:36 用软件 A 32 分」；软件 B 只有 2 分钟，不写。\n"
                "如果中间那个软件 B 用了 20 分钟（够长）→ 它把软件 A 截成两段："
                "前面那 2 分钟不够，不写，只记后面 30 分钟那一条。\n"
                "判读：一个程序累计没到这一项，就不占行；到了就写成一条，"
                "起止取它第一次出现到最后一次结束。\n"
                "★ 中间切走的那个程序自己也够长，才叫「打断」；不够长的切来切去"
                "不算，会被这一条跨过去。\n"
                "★ 中间空着太久（超过这一项）也断开 —— 上午用 10 分钟、晚上又用"
                "10 分钟，那不是一件事。\n"
                "★ 不写的那些分钟不算进合计：表格写多少，合计就是多少。\n"
                "★ 填 0 = 一段一行，多短都写。",
        "type": "number",
        "min": 0,
        "max": 7200,
        "step": 60,
        "unit": "秒",
        "fmt": "duration",
        "zero_label": "全都写",
        "default": 900,
        "apply": "instant",
    },

    # ---------------- 补全提醒 ----------------
    # 2026-11-03 深夜用户（第二十三轮）：
    #   「用户可以设置每天的统计时间，就是非睡觉时间，然后每天在晚上 11:30 的时候
    #    右下角出现一个提示……点一下就自动打开一个时间标签，会自动计算好统计时间中
    #    没有记录的时间……这个功能可以在设置中选择启动或者关闭，几点提醒也可以设置」
    # 所以这里一共五格：开关、几点提醒、一天从几点到几点、多长的空档才值得补。
    {
        "key": "fill_enabled",
        "group": "fill",
        "label": "晚上提醒补记",
        "short": "到点在屏幕右下角直接出补全卡片",
        "hint": "到钟点会在屏幕右下角**直接**出现一张补全小卡片（不打开主界面，"
                "也不用先点通知）。它不会抢走你正在打的字，半小时没人理会自己收掉。"
                "正在全屏玩游戏时先不弹，回到桌面再补。"
                "关掉它就不提醒，页面不会有别的变化。",
        "type": "bool",
        "apply": "instant",
    },
    {
        "key": "fill_time",
        "group": "fill",
        "label": "几点提醒",
        "short": "每天到这个钟点弹一次",
        "hint": "改完立刻生效：设成一分钟以后，站在原地就能看到它弹出来。",
        "type": "time",
        "apply": "instant",
    },
    {
        "key": "day_start",
        "group": "fill",
        "label": "一天从几点算起",
        "short": "起床的钟点，这之前的算睡觉",
        "hint": "举例：22:00 开始玩一个游戏，一直玩到第二天 01:00，中间没停。\n"
                "设成 08:00 → 01:00 那一小时仍算「前一天」，在昨天的页面里能看到完整一条。\n"
                "设成 00:00 → 过了午夜就算新的一天，01:00 会跑到今天的页面。\n"
                "★ 这个点之前的记录不算进「一天」，也不会被当成漏记 —— "
                "睡觉那段时间本来就该是空的。",
        "type": "time",
        "apply": "instant",
    },
    {
        "key": "day_end",
        "group": "fill",
        "label": "一天算到几点",
        "short": "睡觉的钟点，00:00 表示到午夜",
        "hint": "它和上一项一起圈出「一天」的范围，空档只在圈里找，"
                "超出范围的时间一律不管。",
        "type": "time",
        "apply": "instant",
    },
    {
        "key": "fill_min_gap",
        "group": "fill",
        "label": "多长的空档才补",
        "short": "短于这么久的不端上来",
        "hint": "举例：14:00–14:30 在用软件 A，14:31 切去软件 B 两分钟，14:33 又回来用软件 A。\n"
                "中间那两分钟的空白，补起来比漏着还烦。\n"
                "假设这一项设成 20 分钟 → 这种小空白不端上来，只有超过 20 分钟的才提醒。\n"
                "判读：空档比这个数长才端上来，比它短就当你没离开过。\n"
                "★ 调小 = 提醒得多、卡片也长（多了很多小格）；调大 = 只提醒大空档。",
        "type": "number",
        "min": 5,
        "max": 180,
        "step": 5,
        "unit": "分钟",
        "apply": "instant",
    },

    # ---------------- 日记 ----------------
    # 2026-11-02 用户：「每天可以根据一天的时间安排进行自动总结……真的像日记
    # 一样的语言文字，每天晚上 12 点自动总结，这个方式允许可以联网实现」。
    # 这四项就是"联网"要的那点配置：接口、模型、钥匙，外加一个总开关。
    {
        "key": "diary_auto",
        "group": "diary",
        "label": "每天自动写",
        "short": "一天过完之后写那一天",
        "hint": "换天时刻按 day_start 算（默认 08:00），那一天过完才动笔。"
                "关机错过了不要紧：开机时会补上。关掉它就只在你按按钮时写。",
        "type": "bool",
        "apply": "instant",
    },
    {
        "key": "diary_use_llm",
        "group": "diary",
        "label": "用模型写",
        "short": "关 = 本机拼句子，开 = 联网写",
        "hint": "不勾：程序在本机自己拼，不联网、不花钱、立刻写好，"
                "但翻来覆去就那几十个说法。"
                "勾上：把这一天的记录发给下面那个接口，写得更像人话，一篇约 2 分钱。",
        "type": "bool",
        "apply": "instant",
    },
    {
        "key": "diary_api_base",
        "group": "diary",
        "label": "接口地址",
        "short": "OpenAI 格式的地址，默认 DeepSeek",
        "hint": "换成智谱、通义、Kimi 或者本机的 Ollama，填它们各自的地址即可。",
        "type": "text",
        "max_len": 120,
        "apply": "instant",
    },
    {
        "key": "diary_model",
        "group": "diary",
        "label": "模型名",
        "short": "要和上面那家的名字对得上",
        "hint": "DeepSeek 用 deepseek-v4-flash（便宜的那档，一篇日记约 2 分钱）。"
                "填错了会报 404。",
        "type": "text",
        "max_len": 60,
        "apply": "instant",
    },
    {
        "key": "diary_api_key",
        "group": "diary",
        "label": "API Key",
        "short": "留空 = 不联网",
        "hint": "在模型服务商那里申请，形如 sk-…。只在这一台机器上用、只在写日记时用一次；"
                "存在 config\\config.json 里，是明文。",
        "type": "secret",
        "max_len": 200,
        "apply": "instant",
    },

    # ---------------- 数据 ----------------
    {
        "key": "data_dir",
        "group": "data",
        "label": "存放位置",
        "short": "一天一个纯文本文件",
        "hint": "记事本就能打开。想搬走或者备份，整个文件夹复制走就行。",
        "type": "readonly",
        "apply": "-",
    },

    # ---------------- 记录规则 ----------------
    {
        "key": "min_duration_sec",
        "group": "record",
        "label": "最短时长",
        "short": "一条记录待够这么久才写进表格，不够的当没发生",
        "hint": "举例：① 08:00–08:12 用软件 B（12 分钟）　② 08:13–08:15 用软件 A（2 分钟）\n"
                "假设这一项设成 8 分钟 → ① 留下，② 比它短，整条丢掉。\n"
                "设成 30 秒 → ② 也留下，表格上它会由「碎片合并间隔」跟前后拼成一条。\n"
                "判读：这一条没待够这个数，整条不记，等于没发生。\n"
                "★ 丢掉的不留痕迹：表格上看是「这段时间没记录」，补全还会把它当成空档来问你 ——"
                "可你其实一直坐在电脑前。这是这一页里最容易误会的一项。\n"
                "★ 别调大：在几个程序之间来回切、每段只有几十秒时，门槛一高整段都变空白。"
                "11-07 晚上设成 500 秒试过 —— 21:05 玩到 00:42 一直在玩，中间在软件 A 和软件 B 之间"
                "来回切，每段都不到 500 秒，20 分钟真人活动整段消失，补全还来问你那 20 分钟去哪了。\n"
                "★ 觉得表格太碎，调「碎片合并间隔」和「多短算碎片」，不要靠抬这一项。",
        "type": "number",
        "min": 5,
        "max": 3600,
        "step": 5,
        "unit": "秒",
        "fmt": "duration",
        "apply": "restart",
    },
    {
        "key": "idle_timeout_sec",
        "group": "record",
        "label": "多久没动算离开",
        "short": "键鼠停了这么久，就当人不在，这段不记",
        "hint": "举例：你在看一本纸质书，电脑开着但手一直没碰。\n"
                "① 14:00–14:05 你还在操作电脑　② 14:05 之后手停了，屏幕没变\n"
                "假设这一项设成 3 分钟 → 表格上这一行停在 14:08 左右，之后的空白算离开。\n"
                "设成 10 分钟 → 要停 10 分钟才算离开。\n"
                "判读：手停住的时长超过这个数，后面那段就不记了。\n"
                "★ 全屏、或当前程序正在出声（看视频、听歌、开会）时，改用下面那一项更长的门槛 —— "
                "看视频手不动是正常的，不该算离开。\n"
                "★ 填 0 = 不判断，手停多久都照记。",
        "type": "number",
        "min": 0,
        "max": 3600,
        "step": 30,
        "unit": "秒",
        "fmt": "duration",
        "zero_label": "已关闭",
        "apply": "restart",
    },
    {
        "key": "idle_relax_sec",
        "group": "record",
        "label": "全屏/有声时放宽到",
        "short": "看视频、听歌时用这个更长的门槛",
        "hint": "举例：全屏看一部电影，90 分钟里手一下都没动过。\n"
                "假设这一项设成 30 分钟 → 只要全屏或者在出声，就按 30 分钟算，"
                "不会因为手不动被当成离开。\n"
                "怎么选档：当前窗口全屏、或它正在出声 → 用这个数；其余情况 → 用上面那一项。\n"
                "★ 设成和上一项一样 = 不放宽，等于关掉这个照顾。",
        "type": "number",
        "min": 60,
        "max": 7200,
        "step": 60,
        "unit": "秒",
        "fmt": "duration",
        "apply": "restart",
    },
    {
        "key": "reconcile_sec",
        "group": "record",
        "label": "多久核对一次",
        "short": "隔一阵自己核对一遍，防止有程序悄悄漏记",
        "hint": "举例：你双击打开一个游戏。它有管理员权限，不往外报「窗口切换」，"
                "表格上就一直写着刚才那个程序 —— 明明已经在游戏里了。\n"
                "假设这一项设成 5 分钟 → 最多 5 分钟后自动核对一次前台窗口，把它改回来。\n"
                "判读：这个数就是「最多能错多久」。\n"
                "要防的就是这两种：管理员权限的程序（游戏、安装器）收不到窗口事件；"
                "钩子被系统悄悄回收。\n"
                "★ 填 0 = 关掉核对，不建议 —— 漏掉的那段补不回来。",
        "type": "number",
        "min": 0,
        "max": 3600,
        "step": 30,
        "unit": "秒",
        "fmt": "duration",
        "zero_label": "已关闭",
        "apply": "restart",
    },

    # ---------------- 过滤 ----------------
    {
        "key": "exclude_exe",
        "group": "filter",
        "label": "不记录的进程",
        "short": "整个程序都不记，它开什么窗口都不记",
        "hint": "填 exe 文件名，不是软件的中文名 —— 任务管理器要写 Taskmgr.exe。"
                "这一道比下面那道狠：整个程序被挡掉之后，下面那句标题黑名单"
                "对它已经没用了，写了也不会被执行。"
                "C:/Windows 下的系统零件（dwm、sihost、输入法候选窗这些）本来就不记，"
                "不用往这里加。",
        "type": "tags",
        "max_items": 60,
        "max_len": 60,
        "apply": "restart",
    },
    {
        "key": "exclude_title_keywords",
        "group": "filter",
        "label": "标题黑名单",
        "short": "标题含这些词的窗口不记，同程序别的窗口照记",
        "hint": "例：加上「任务管理器」，只有标题里带这四个字的那类窗口被挡掉，"
                "同一个程序换个标题照样记。它挡的是某一个窗口，不是整个软件 —— "
                "所以适合挡浏览器里某类页面，不适合封一个程序。",
        "type": "tags",
        "max_items": 60,
        "max_len": 30,
        "apply": "restart",
    },
]

FIELDS_BY_KEY = {f["key"]: f for f in FIELDS}

# 界面只显示这些键（其余的内部键不下发）
PUBLIC_KEYS = [f["key"] for f in FIELDS]


def validate(key, value):
    """校验单个设置。返回 (规范化后的值, 错误信息)。错误信息为 None 表示通过。"""
    f = FIELDS_BY_KEY.get(key)
    if f is None:
        return None, f"未知设置项：{key}"
    if f["type"] == "readonly":
        return None, f"「{f['label']}」不可修改"

    t = f["type"]
    if t == "enum":
        ok = {o["value"] for o in f["options"]}
        if value not in ok:
            return None, f"「{f['label']}」只能取 {' / '.join(sorted(ok))}"
        return value, None

    if t == "number":
        try:
            n = float(value)
        except (TypeError, ValueError):
            return None, f"「{f['label']}」要填数字"
        if n != int(n):
            return None, f"「{f['label']}」要填整数"
        n = int(n)
        if n < f["min"] or n > f["max"]:
            return None, f"「{f['label']}」要在 {f['min']} – {f['max']} 之间"
        return n, None

    if t == "bool":
        if not isinstance(value, bool):
            return None, f"「{f['label']}」只能是开或关"
        return value, None

    if t == "text":
        s = str(value or "").strip()
        if not s:
            return None, f"「{f['label']}」不能为空"
        if len(s) > f.get("max_len", 40):
            return None, f"「{f['label']}」最多 {f.get('max_len', 40)} 个字"
        return s, None

    # 钟点：存成 `HH:MM`。收 `9:5` / `0905` / `9点` 这些写法（解析只有一处，
    # 见 ui/edits.py 的 norm_hhmm —— 这里再写一份，迟早两份口径打架）。
    # ★ 允许 24:00：统计到几点用得上（00:00 也认，两个写法都读作午夜）。
    if t == "time":
        import ui.edits as _edits
        s = _edits.norm_hhmm(value)
        if not s:
            return None, f"「{f['label']}」要写成 23:30 这样"
        return s, None

    # 和 text 一样，但**允许空**：空 = 没填 / 清掉（比如把 Key 删了不再联网）。
    # 界面上用 password 框显示，不把一长串钥匙摆在屏幕上。
    if t == "secret":
        s = str(value or "").strip()
        if len(s) > f.get("max_len", 200):
            return None, f"「{f['label']}」最多 {f.get('max_len', 200)} 个字符"
        return s, None

    if t == "tags":
        if not isinstance(value, list):
            return None, f"「{f['label']}」要是一个列表"
        out, seen = [], set()
        for it in value:
            s = str(it or "").strip()
            if not s:
                continue
            if len(s) > f.get("max_len", 60):
                return None, f"「{f['label']}」单项最多 {f.get('max_len', 60)} 个字：{s[:12]}…"
            k = s.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(s)
        if len(out) > f.get("max_items", 60):
            return None, f"「{f['label']}」最多 {f.get('max_items', 60)} 项"
        return out, None

    return None, f"「{f['label']}」类型不支持"
