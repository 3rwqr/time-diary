# -*- coding: utf-8 -*-
"""设置项清单的自测（只看 schema，不点界面）。

    python tests/test_settings.py

为什么要这个测试（2026-11-05，用户原话）：
    「设置界面太乱了，解释也乱，排布也乱」

    那次把每一项拆成了两层：
        short  一句话，印在标题下面（这一项管什么）
        hint   详细说明，点「?」才展开（后果、默认值、坑）

    拆完就多了一条规矩：**两段都得有，而且一句话不能又把详细说明压回来**。
    这句话没法靠肉眼守 —— 以后再有人加一项、顺手把五句话塞进 short，
    界面就又变回原来那张"一屏只能看三四项"的纸。

测这些东西：
  一 每一项都有 label / short，短句不超过 26 个字（一行半之内）
  二 短句是短句：不许拿句号分成好几件事，也不许和详细说明一模一样
  三 每一项都挂在存在的分组上，分组都挂在存在的段上
  四 分组顺序 = 段内出现顺序，段里的每一组都有至少一项
  五 键名不重复；枚举值不重复；数字项的 min ≤ max
  六 界面能改的键，validate 都认（拿当前值原样过一遍校验）
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ui.config_schema as CS   # noqa: E402

OK = 0
SHORT_MAX = 26          # 一句话的上限：46ch 的栏宽下大概一行半


def ck(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        raise SystemExit(f"  ✗ {name} {detail}")


def main():
    groups = {g["id"]: g for g in CS.GROUPS}
    sections = {s["id"]: s for s in CS.SECTIONS}

    # ---- 一、每一项都有 label / short，短句够短 ----
    print("\n【一】每个设置项都有一句话")
    for f in CS.FIELDS:
        ck(f"{f['key']} 有 label", bool(f.get("label")))
        ck(f"{f['key']} 有 short", bool(f.get("short", "").strip()))
    long_short = [(f["key"], f["short"], len(f["short"]))
                  for f in CS.FIELDS if len(f.get("short", "")) > SHORT_MAX]
    ck(f"一句话都不超过 {SHORT_MAX} 个字", not long_short, long_short)
    long_label = [(f["key"], f["label"]) for f in CS.FIELDS if len(f["label"]) > 10]
    ck("标题都不超过 10 个字", not long_label, long_label)

    # ---- 二、短句是短句 ----
    print("\n【二】一句话只讲一件事")
    multi = [(f["key"], f["short"]) for f in CS.FIELDS
             if f["short"].count("。") or f["short"].count("；")]
    ck("一句话里没有句号 / 分号（那说明塞了第二件事）", not multi, multi)
    same = [f["key"] for f in CS.FIELDS if f.get("hint", "").strip() == f.get("short", "").strip()]
    ck("详细说明和一句话不是同一句（否则「?」点开没东西）", not same, same)
    for f in CS.FIELDS:
        ck(f"{f['key']} 的详细说明比一句话长",
           len(f.get("hint", "")) > len(f.get("short", "")))

    # ---- 三、分组 / 段都对得上 ----
    print("\n【三】项挂在组上、组挂在段上")
    bad_group = [f["key"] for f in CS.FIELDS if f.get("group") not in groups]
    ck("每一项的分组都存在", not bad_group, bad_group)
    bad_sec = [g["id"] for g in CS.GROUPS if g.get("section") not in sections]
    ck("每一组所属的段都存在", not bad_sec, bad_sec)
    ck("组和段都有标题",
       all(g.get("title") for g in CS.GROUPS) and all(s.get("title") for s in CS.SECTIONS))

    # ---- 四、顺序与完整性 ----
    print("\n【四】段里没有空组，顺序不乱")
    empty = [g["id"] for g in CS.GROUPS
             if not [f for f in CS.FIELDS if f.get("group") == g["id"]]]
    ck("没有空的分组", not empty, empty)
    for s in CS.SECTIONS:
        mine = [g["id"] for g in CS.GROUPS if g["section"] == s["id"]]
        ck(f"「{s['title']}」底下有组", bool(mine))
        order = [i for i, g in enumerate(CS.GROUPS) if g["section"] == s["id"]]
        ck(f"「{s['title']}」的组在表里是连在一起的", order == list(range(min(order), max(order) + 1)))
    # 段在表里也必须连在一起，否则页面会"上段-下段-上段"来回切
    for i, s in enumerate(CS.SECTIONS):
        idx = [n for n, g in enumerate(CS.GROUPS) if g["section"] == s["id"]]
        if i + 1 < len(CS.SECTIONS):
            nxt = [n for n, g in enumerate(CS.GROUPS) if g["section"] == CS.SECTIONS[i + 1]["id"]]
            ck(f"「{s['title']}」的组排在「{CS.SECTIONS[i + 1]['title']}」前面", max(idx) < min(nxt))

    # ---- 五、键名与取值 ----
    print("\n【五】键名和取值不打架")
    keys = [f["key"] for f in CS.FIELDS]
    ck("键名不重复", len(keys) == len(set(keys)), [k for k in keys if keys.count(k) > 1])
    for f in CS.FIELDS:
        if f["type"] == "enum":
            vals = [o["value"] for o in f["options"]]
            ck(f"{f['key']} 的选项不重复", len(vals) == len(set(vals)))
            ck(f"{f['key']} 的选项都有中文名", all(o.get("label") for o in f["options"]))
        if f["type"] == "number":
            ck(f"{f['key']} 的 min ≤ max", f["min"] <= f["max"])
            ck(f"{f['key']} 的步长是正数", f.get("step", 1) > 0)

    # ---- 六、validate 认得这些键 ----
    print("\n【六】界面能改的键，校验都认")

    def sample(f):
        """按类型给一个"肯定合法"的值。别用字典一次算完：number 才有 min。"""
        t = f["type"]
        if t == "enum":
            return f["options"][0]["value"]
        if t == "number":
            return f["min"]
        if t == "bool":
            return True
        if t == "time":
            return "08:00"
        if t == "secret":
            return ""
        if t == "tags":
            return []
        return "x"

    for f in CS.FIELDS:
        if f["type"] == "readonly":
            v, err = CS.validate(f["key"], "x")
            ck(f"{f['key']} 是只读的，改它会报错", err is not None)
            continue
        v, err = CS.validate(f["key"], sample(f))
        ck(f"{f['key']} 收得下正常值", err is None, err)

    print(f"\n=== {OK} 项通过，0 项失败 ===")


if __name__ == "__main__":
    main()
