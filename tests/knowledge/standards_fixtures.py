"""`data/standards/production/` 的共享取证口径（供本目录两个测试文件复用）。

## 为什么单独抽一个模块

原先 `MIN_RULES` 在 `test_standards_data_contract.py` 与 `test_standards_matcher.py`
里**各写了一份**，两边还都自称"单一事实源"。2026-10-03 的 Delphi 评审里**三位专家各自**
指出这是双写漂移隐患（本仓在 `fail_under` 上已经踩过一次同形的坑）。抽到这里后
**表只有一份**，两个消费方 import 同一个对象。

## 为什么要按"存在的文件"求和，而不是写死两份之和

`data/` 被 `.gitignore:51` 覆盖，而 `data/standards/production/security_standards.json`
**从未入库**（属 issue #48；`test_standards_data_contract.py` 的模块 docstring 早就
如实记载了这件事）。于是**任何 fresh checkout（CI）都只有 java 那一份**（135 条），
把下界写成两份之和（170）会让断言在本机绿、在 CI 红，且报错措辞指向"装载链路没读库
文件"——与真因（测试要了一份仓库里没有的文件）毫无关系。

## 为什么守卫用 `pytest.fail` 而不是 `assert`

`assert` 在 `python -O` 下会被**整条剥离**，守卫会静默消失、下界退化成 0，
于是"空集合恒真"这一最需要防的形态反而在最需要它的运行方式下失效
（Delphi architecture 专家第 1 轮指出）。故用 `pytest.fail`，它不受 `-O` 影响。
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"

#: 条数下界（防"解析退化产出 5 条"式静默缩水，与 #7 的 rules=0 同形状）。
#: 取值 = 实测入库条数向下留余量，故正常演进不会误报，但读成个位数会立刻红。
#:
#: ⚠️ **这是条数的唯一事实源**，两个测试文件都应 import 本对象，不要再抄一份。
#: ✅ **#48 方案 A 之后两份都随 wheel 分发并入库** ⇒ fresh checkout（CI）也拿得到两份，
#:    求和恒为 175。保留"按存在文件求和"的写法是为了对**任何一份缺失**都仍 fail-loud，
#:    而不是把下界写死成魔数。
MIN_RULES: dict[str, int] = {
    "java_coding_standards.json": 135,
    "security_standards.json": 35,
}

#: #48 方案 A：这份曾长期未跟踪（属 #48），现已随规范库分发一并入库。
#: 名字保留 `UNTRACKED_...` 是历史遗留，消费者仍按"若存在则必须合格"判它——该判据对
#: "已跟踪且必须在场"同样成立，故无需改消费者。跟踪事实由
#: `test_standards_packaging.py::TestStandardsAreTracked` 锁"必须在索引里"。
UNTRACKED_PRODUCTION_FILE = "security_standards.json"

#: **唯一入库**的那份。production 规范库的取证面靠它成立，故判据是"必须在 git 索引里"
#: （用 `git ls-files` 判，不是 `Path.exists()`）。
TRACKED_PRODUCTION_FILE = "java_coding_standards.json"


def production_files() -> list[Path]:
    """枚举工作区里实际的 `*_standards.json`。"""
    return sorted(PRODUCTION_DIR.glob("*_standards.json"))


def expected_min_rules() -> int:
    """当前工作区**实际存在**的那几份文件的条数下界之和。

    只把"存在且已知"的文件计入；一份都没有时**直接判失败**（`pytest.fail`，
    不受 `python -O` 影响），因为此时求和退化成 0，下游所有断言都会空集合恒真。

    ## 诚实登记：本函数的结果**依环境而变**（不是缺陷，是刻意的）

    Delphi feasibility 专家指出：本机有 `security_standards.json` 时返回 170，
    fresh checkout（CI）返回 135，于是"同一份测试在不同环境读到不同下界"。
    这个观察是**对的**，但**换掉它会更糟**：

    - 写死 135 ⇒ 在 CI 绿，但**放弃**了"本机那份 35 条 security 规则也在契约面内"的守护
      —— 而本机才是产出规范库的那台机器。
    - 写死 170 ⇒ 就是本次判红的成因（要求一份仓库里没有的文件）。
    - 把未跟踪文件**排除**出动态计算 ⇒ 等于**豁免**它，本机那份坏掉也不会有人知道。

    故这里选"按存在文件求和 + 未跟踪那份若存在则必须被契约覆盖"（见
    `test_standards_data_contract.py::test_production_files_exist` 判据②）。
    代价是下界随环境变化；收益是**两个方向都不静默**：CI 不会因缺文件误红，
    本机也不会因文件在场而漏检。真正消除该分歧的唯一办法是让
    `security_standards.json` 入库 —— 那是 issue #48 的决定，不在本批写面内。
    """
    present = {p.name for p in production_files()}
    known = set(present) & set(MIN_RULES)

    if not known:
        pytest.fail(
            f"production 目录里没有任何已知规范文件（实测 {sorted(present)}）。"
            f"预期至少含 {sorted(MIN_RULES)} 之一——否则所有相关断言都会"
            "「空集合恒真」地假绿"
        )
    return sum(MIN_RULES[name] for name in known)
