"""验证兜底对账（reconcile）在三种情况下都对。

为什么要单独测：对账是「钩子漏了事件」时的保命机制，正常用电脑时它什么都不做，
正因为平时不触发，才更需要确认它触发时是对的。

不真开窗口，直接喂给它一份假的「当前窗口清单」：

  场景 1  清单里有、账上没有  → 必须补一条（UIPI 漏了「打开」事件）
  场景 2  账上有、清单里没有  → 必须结算掉（钩子被回收，漏了「关闭」事件）
  场景 3  两边一致            → 一个字都不能改

用法：python tests/test_reconcile.py
"""

import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import collector.recorder as R  # noqa: E402


class FakeResolver:
    def resolve(self, exe, title):
        return ("测试程序", "test")

    def save_unknown(self):
        pass


class FakeWatcher:
    def __init__(self):
        self.alive = {}

    def reset_alive(self):
        self.alive = {}

    def seed(self, hwnd, exe, title):
        self.alive[hwnd] = exe


def make_session(exe, start, promoted=False, last=None):
    return {
        "sid": R.make_sid(exe, start),
        "exe": exe,
        "app": "测试程序",
        "title": "老标题",
        "start": start,
        "end": None,
        "last": last or start,
        "src": "test",
        "promoted": promoted,
    }


def run_case(name, active, fake_snap, cfg):
    """跑一次对账，返回 (日志行, active 剩余, closed 数量)。"""
    tmp = tempfile.mkdtemp()
    old_snap = R.collect_snapshot
    old_stdout = sys.stdout
    import io
    buf = io.StringIO()
    try:
        R.collect_snapshot = lambda cfg, resolver: fake_snap
        sys.stdout = buf
        closed = []
        ctx = {"data_dir": tmp, "last_reconcile": 0}
        R.reconcile(cfg, FakeResolver(), active, closed, FakeWatcher(), ctx)
        sys.stdout = old_stdout
    finally:
        R.collect_snapshot = old_snap
        sys.stdout = old_stdout
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    shutil.rmtree(tmp, ignore_errors=True)
    return lines, active, closed


def main():
    cfg = {"min_duration_sec": 60, "data_dir": "data"}
    now = datetime.now()
    t_ago_3min = (now - timedelta(minutes=3)).isoformat(timespec="milliseconds")
    t_ago_1min = (now - timedelta(minutes=1)).isoformat(timespec="milliseconds")
    t_ago_10sec = (now - timedelta(seconds=10)).isoformat(timespec="milliseconds")

    fails = 0

    # ---------- 场景 1：窗口开着，账上没有 → 补一条 ----------
    active = {}
    snap = {"C:/fake/newapp.exe": {
        "title": "新窗口", "fg": True, "app": "测试程序", "src": "test",
        "hwnds": [111],
    }}
    lines, active, closed = run_case("补开", active, snap, cfg)
    ok = "C:/fake/newapp.exe" in active and len(closed) == 0
    print(f"场景1 清单有、账上没有 → {'✅ 补上了' if ok else '❌ 没补上'}"
          f"（active={list(active)}，输出={lines}）")
    fails += 0 if ok else 1

    # ---------- 场景 2：账上有、其实关了 → 结算 ----------
    #   2a 3 分钟前开的，最后一次看见是 1 分钟前（现实里 flush 每 60 秒刷新 last）
    #      → 结算成「3 分钟前 → 1 分钟前」，2 分钟，够门槛，该转正
    active = {"C:/fake/old.exe": make_session("C:/fake/old.exe", t_ago_3min,
                                              last=t_ago_1min)}
    lines, active, closed = run_case("补结算-够时长", active, {}, cfg)
    ok = (len(closed) == 1 and not active
          and closed[0]["end"] == t_ago_1min and closed[0]["promoted"])
    print(f"场景2a 账有、实际已关、活够时长 → "
          f"{'✅ 转正并结算' if ok else '❌ 不对'}（closed={len(closed)}，"
          f"end={closed[0]['end'][11:23] if closed else '-'}，"
          f"应为 {t_ago_1min[11:23]} 即最后看见那一刻，不多算）")
    fails += 0 if ok else 1

    #   2b 活不够：应该丢掉，不进 closed
    active = {"C:/fake/short.exe": make_session("C:/fake/short.exe", t_ago_10sec)}
    lines, active, closed = run_case("补结算-不够时长", active, {}, cfg)
    ok = len(closed) == 0 and not active
    print(f"场景2b 账有、实际已关、只活 10 秒 → "
          f"{'✅ 丢掉了' if ok else '❌ 不对'}（closed={len(closed)}）")
    fails += 0 if ok else 1

    # ---------- 场景 3：两边一致 → 一个字都不改 ----------
    s = make_session("C:/fake/same.exe", t_ago_3min, last=t_ago_1min)
    active = {"C:/fake/same.exe": s}
    snap = {"C:/fake/same.exe": {
        "title": "同一个", "fg": True, "app": "测试程序", "src": "test",
        "hwnds": [222],
    }}
    lines, active, closed = run_case("一致", active, snap, cfg)
    ok = "C:/fake/same.exe" in active and not closed and not lines
    print(f"场景3 两边一致 → {'✅ 没动它' if ok else '❌ 乱动了'}"
          f"（active={list(active)}，输出={lines}）")
    fails += 0 if ok else 1

    print()
    print("=" * 46)
    print("全部通过" if fails == 0 else f"有 {fails} 个场景不对")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
