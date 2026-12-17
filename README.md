# 时间日记

一个只在 Windows 上跑的本地时间记录器。它记下「几点在用什么程序、待了多久」，
把碎片拼成一张时间表，晚上自动写成一篇日记。

只读窗口标题和进程名 —— **不截图、不录屏、不读文件内容、不上传任何东西**。

![主界面](docs/images/day.png)

## 它做什么

| | |
|---|---|
| **记录** | 前台窗口是什么、活了多久。窗口开关时立刻知道，另有 5 分钟一次的核对兜底 |
| **整理** | 碎片按间隔拼成时段；`chrome.exe` 翻成「用 Edge 上网」，认不出来的留一条等你自己命名 |
| **写日记** | 默认用本机规则拼句子（不联网、毫秒出结果）；也可以填一个模型接口，让它写得更像人话 |
| **补空档** | 到点提醒你补上白天漏记的几段，一段一段填，填完自动重写日记 |
| **改名字** | 表格里冒出英文名（游戏、小工具），当场改成中文。改一次以后不再问；不想改的点一下「以后不问」，也不再问 |

补全小窗（贴着桌面右下角出现，不抢焦点，没人理就自己收）：

<img src="docs/images/fill-card.png" width="430" alt="补全空余时间">

## 它不做什么

- 不上传任何数据。唯一的网络请求是**你自己配置的**模型接口；没填 Key 就一次都不发。
- 不截图、不录键盘、不读网页内容 —— 只拿得到窗口标题那一行字。
- 不需要数据库。一天一个 `.jsonl` 纯文本文件，记事本就能打开翻。

## 下载（不用装 Python）

**[⬇ 下载便携版](https://github.com/3rwqr/time-diary/releases/latest)** —— 压缩包约 17 MB，
里面自带一份 Python 运行时，解压即用，不联网、不安装、不写注册表。

1. 解压到一个固定的文件夹（比如 `D:\时间日记`）。**别在压缩包预览窗口里直接双击**，
   那样每次都要重新解压，记录会丢。
2. 双击 **`启动.bat`**
3. 右下角托盘出现钟表图标就是开始记了；左键点它看界面，右键退出

记录、设置、日志都在这个文件夹里（`data\`、`config\`、`logs\`），拷贝整个文件夹就是备份。
升级时把新压缩包解压覆盖到原文件夹，**保留 `data\` 和 `config\`**。

## 跑起来（从源码 · 需要自备 Python）

> **便携版不需要 Python。** 这一节只给「想从源码跑」或「想改代码」的人看；
> 只是自己用的话，用上面的便携版就行，不用往下读。

**要求**：Windows 10 / 11，Python 3.11 以上。纯标准库，不用 `pip install` 任何东西。

1. 下载或 clone 这个仓库
2. 双击 **`启动.bat`**
   - 它依次在 `config/python.txt`、`PATH`、常见安装位置里找一个能用的 Python
   - 一个都找不到时，把解释器路径写进 `config/python.txt` 就行
3. 托盘出现图标，界面自己弹出

第一次启动会自动从 `config/config.example.json` 复制出 `config/config.json`。

**停止**：右键托盘图标 → 退出。图标被 Windows 折叠起来看不见时，双击 `停止.bat`。

**可选**：`pip install pycaw` 之后，程序能判断「这个窗口是不是在放声音」，
从而在你看视频时把「人离开」的判定从 3 分钟放宽到 30 分钟。不装只会多记一点，不会记错。

## 目录结构

```
时间日记/
├─ 启动.bat / 停止.bat      双击入口（GBK 编码，别存成 UTF-8）
├─ tray.py                  ★ 托盘常驻进程：图标、单实例、管子进程、提醒
├─ stop.py                  优雅停止（给 停止.bat 用）
├─ bootstrap.py             首次运行：生成 config.json
├─ collector/               采集层：只看窗口，不截图
│   ├─ recorder.py          ★ 主循环（事件驱动 + 5 分钟对账）
│   ├─ window_hook.py       SetWinEventHook 订阅窗口开关
│   ├─ window_filter.py     什么窗口值得记（唯一判据）
│   ├─ winapi.py            枚举窗口 / 空闲秒数 / 前台 / 是否全屏
│   └─ audio.py             是否在放声音（可选 pycaw，没装自动降级）
├─ store/store.py           读写 jsonl（临时文件 + 原子替换）
├─ naming/                  exe → 人话名字（纯规则，不联网）
├─ names/                   词库；overrides / unknown 是个人数据，不入库
├─ ui/
│   ├─ server.py            本地 HTTP 服务，只监听 127.0.0.1
│   ├─ config_schema.py     设置项声明 + 校验（白名单）
│   ├─ diary*.py            日记：取数、规则生成、措辞
│   ├─ edits.py/notes.py/fill.py   手改、备注、补空档
│   └─ static/              前端（原生 JS + CSS，没有构建步骤）
│       └─ img/             每段的天空图 sky/s1–s9、总结卡背景 bg/b1–b9
├─ tests/                   自测脚本（python tests/run_all.py 一次跑完）
├─ tools/                   图标生成、日志清理、记录清洗
├─ config/                  配置；config.json 含个人设置与 API Key，不入库
├─ data/                    你的记录、日记、补全草稿（不入库）
├─ img/                     背景素材：一张九宫格母图 + 从它切出的 9 张
└─ docs/                    使用说明 / 产品与调研
```

## 数据在哪

全部在 `data/`，一天一个文件：

| 路径 | 内容 |
|---|---|
| `data/2026-11-06.jsonl` | 那一天的原始记录，一行一条 |
| `data/diary/2026-11-06.json` | 那天生成的日记（以及你手改过的正文） |
| `data/edits/` | 你在表格里改过的行（原始记录一个字节都不动） |
| `data/fill/` | 补空档的草稿 |
| `data/notes/` | 你补的说明 |

备份 = 把整个 `data` 目录复制走。换电脑同理。

## 配置

`config/config.json`（或界面里的「设置」页，改的是同一份文件）。
每一项都有 `_开头` 的说明字段，直接读就行。少数设置改完要重启采集器，设置页会提示。

端口默认 `45231`。撞上别的程序时，设置页换一个即可 —— 托盘会核对「这个端口上的是不是自己」，
不会把浏览器指向别人的网页。

## 隐私

`.gitignore` 排除了这些，请不要改成公开提交：

```
data/                 你的日记和窗口标题记录
logs/                 运行日志与调试截图
config/config.json    本机设置、模型 API Key
names/overrides.json  你改过的程序名
names/unknown.json    认不出来的程序（含本机安装路径）
```

`img/` 里的背景图是 AI 生成的素材，跟着代码一起走，可以随意替换成自己的风格。
换图时注意一点：每天用哪张是记在 `data/scenery.json` 里的，
往文件夹里增删图片会让历史日子的背景整体错位（昨天的花海今天翻开变星空）。

## 开发

- 没有构建步骤：改完 `ui/static/` 下的文件，按 F5 就能看到。
- 一条命令跑完所有自测：

```text
python tests/run_all.py
```

默认跳过 3 支需要真实窗口的（`test_hook2` / `test_minimize` / `test_win`，它们会弹窗、抢焦点）。
`--all` 连它们一起跑，`--skip fillguard` 跳过需要 Win32 的那支。

```text
tests/test_fillguard.py   提醒 / 卡片 / 窗口裁剪（项数最多的一份）
tests/test_settings.py    设置项白名单校验
tests/test_diary.py       日记生成与手改保留
tests/test_diary_rule.py  本地规则写日记
tests/test_fill.py        空档计算
tests/test_hold.py        等全屏程序关掉（进程等待 / 句柄参数）
tests/test_fit.py         小窗卡片按内容收矮（窗口标题 → 改窗口大小）
tests/test_crossday.py    跨零点 / 一天从几点算起
tests/test_front.py       前端脚本开机自检（顶层真执行一遍 + 出错要有提示）
tests/test_reconcile.py   对账
...
```

- `python tools/clean_logs.py` 先看 `logs/` 里能清掉什么（默认只列不删，`--apply` 才真删）。
- 代码注释是中文，写的是「为什么这么定」而不是「这行在干什么」。

## 状态

当前版本见 [`VERSION`](VERSION)。推上去之后，每一次提交都会在 GitHub Actions 上跑一遍自测
（`.github/workflows/tests.yml`，Windows + Python 3.11 / 3.13）。

这个项目只有一个人在做，测试是唯一的防线 —— 所以它宁可多几支慢的，也不少一支。

## 文档

- [`docs/说明.md`](docs/说明.md) —— 使用说明，从安装到每一项设置在做什么
- [`docs/PRODUCT.md`](docs/PRODUCT.md)、[`docs/RESEARCH.md`](docs/RESEARCH.md) —— 做之前想过什么、跟同类软件比过什么

## 怎么彻底删掉

这个程序不在系统里装任何东西，删干净就四步：

1. 右键托盘图标 → 退出（或双击 `停止.bat`）
2. 托盘右键 → 取消勾选「开机自启」（会在「启动」文件夹里删掉一个快捷方式）
3. 删掉整个程序目录 —— `data/` 就是你的全部记录，一起没了
4. 如果你想留着记录，只把 `data/` 复制走，其余全删

注册表、服务、驱动一概没动过，不用清理工具。

## 许可

[MIT](LICENSE)。

`img/` 和 `ui/static/img/` 里的背景图是 AI 生成的，跟着 MIT 一起用，随便替换。

前端内置两个第三方库，各自的许可见其目录：
[vanilla-calendar](ui/static/vendor/vanilla-calendar/LICENSE.txt)（MIT）、
[Lucide](ui/static/vendor/lucide/LICENSE.txt)（ISC）。
