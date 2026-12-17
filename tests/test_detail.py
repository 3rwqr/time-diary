"""「干了啥」解析的回归测试。改 naming/detail.py 之前先跑一遍这个。

都是真事：每一条用例背后都是一个具体的窗口标题，不是编的。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from naming.detail import detail, _clean          # noqa: E402
from collector.recorder import note_title, MAX_TITLES   # noqa: E402

OK = 0
FAIL = 0


def check(name, got, want):
    global OK, FAIL
    if got == want:
        OK += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}\n      得到 {got!r}\n      期望 {want!r}")


print("一、剥壳（只去尾巴，不动内容）")
check("视频网站视频标题去掉站点名和栏目名",
      _clean("Vibe知识大赏 | 大模型推理引擎vLLM 是什么？ - 视频站"),
      "大模型推理引擎vLLM 是什么？")
check("Edge 多标签 + 配置文件 + 零宽空格",
      _clean("预览 和另外 2 个页面 - 个人 - Microsoft\u200b Edge"),
      "预览")
check("VS Code 去掉两层尾巴之下的那一层",
      _clean("detail.py - 时间日记 - Visual Studio Code"),
      "detail.py - 时间日记")
check("未读计数前缀",
      _clean("(3) 微信"), "微信")
check("完整路径只留文件名",
      _clean(r"C:\Users\someone\Desktop\笔记.md - 记事本"),
      "笔记.md")

print("\n二、什么时候该闭嘴（返回空 = 只显示程序名）")
check("标题就是程序名",
      detail("刷短视频", "短视频"), "")
check("标题是程序名的英文写法",
      detail("videob新", "videob"), "")
check("WorkBuddy 的标题永远是它自己",
      detail("用WorkBuddy", "WorkBuddy"), "")
check("视频网站首页那串颜文字",
      detail("看视频", "视频站 (゜-゜)つロ 干杯~-videoa"), "")
check("游戏不再重复一遍（app 已经写了「玩单机游戏」）",
      detail("玩单机游戏", "Some Game Title"), "")
check("空标题", detail("用Edge上网", ""), "")

print("\n三、什么时候该开口")
check("视频网站真视频",
      detail("看视频", "【硬核】十分钟讲清楚 SSE 和 WebSocket 的区别 - 视频站"),
      "【硬核】十分钟讲清楚 SSE 和 WebSocket 的区别")
check("歌名 - 歌手（歌手是有用的，别当尾巴剥掉）",
      detail("听歌（某小众）", "某首歌 - 某歌手"), "某首歌 - 某歌手")
check("豆包的对话名",
      detail("豆包", "令牌层解释 - 豆包"), "令牌层解释")
check("网页标题", detail("用Edge上网", "关于冷启动 - 知乎 - 个人 - Microsoft Edge"),
      "关于冷启动 - 知乎")
check("文件名哪怕只有三个字也不能扔",
      detail("用VS Code", "a.py - 时间日记 - Visual Studio Code"), "a.py - 时间日记")

print("\n四、一条记录里换过好几个标题")
s = {}
note_title(s, "视频站 干杯")
check("第一个标题进去", s["titles"], ["视频站 干杯"])
note_title(s, "视频A")
note_title(s, "视频A")
check("重复的不重复记", s["titles"], ["视频站 干杯", "视频A"])
check("title 字段跟着最新走", s["title"], "视频A")
for i in range(30):
    note_title(s, f"第{i}个")
check(f"最多留 {MAX_TITLES} 个，满了丢最早的",
      len(s["titles"]), MAX_TITLES)
check("丢的是最早的，不是最新的",
      s["titles"][-1], "第29个")

print(f"\n{'=' * 50}\n{OK} 项通过，{FAIL} 项失败")
raise SystemExit(1 if FAIL else 0)
