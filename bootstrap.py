"""第一次运行时的准备工作：把示例配置复制成真的配置。

为什么需要这个文件：
  仓库里故意**没有** `config/config.json` —— 那里面会写模型 API Key 和个人设置，
  不该跟着代码公开。但程序启动时要读它，缺了就直接抛异常。
  所以第一次启动时从 `config/config.example.json` 复制一份出来。

只用标准库；被 tray.py / ui/server.py 在 load_config 之前调用。
"""

import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(ROOT, "config", "config.json")
EXAMPLE = os.path.join(ROOT, "config", "config.example.json")
VERSION_FILE = os.path.join(ROOT, "VERSION")
FALLBACK_VERSION = "0.1.0"


def read_version() -> str:
    """程序版本，取自根目录的 VERSION 文件。

    为什么要单独一个文件：这个项目不发 PyPI、不打包 exe，没有天然的地方放版本号。
    而「你用的是哪一版」是别人反馈问题时第一句要问的 —— 没有它，
    只能靠 git 提交号，普通人看不懂。
    """
    try:
        with open(VERSION_FILE, "r", encoding="utf-8") as f:
            v = f.read().strip()
        return v or FALLBACK_VERSION
    except OSError:
        return FALLBACK_VERSION       # 文件被删了也不该让程序起不来


def ensure_config() -> str:
    """保证 config/config.json 存在，返回它的路径。

    已存在就什么都不做（绝不覆盖用户改过的设置）。
    示例文件也找不到时，交给调用方按原来的方式报错 —— 那时候确实该报。
    """
    if os.path.exists(CONFIG):
        return CONFIG
    if os.path.exists(EXAMPLE):
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        shutil.copyfile(EXAMPLE, CONFIG)
    return CONFIG
