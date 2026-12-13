"""`data/standards/production/` 的共享取证口径（供本目录两个测试文件复用）。

## 为什么单独抽一个模块

原先 `MIN_RULES` 在 `test_standards_data_contract.py` 与 `test_standards_matcher.py`
里**各写了一份**，两边还都自称"单一事实源"。2026-10-03 的 Delphi 评审里**三位专家各自**
指出这是双写漂移隐患（本仓在 `fail_under` 上已经踩过一次同形的坑）。抽到这里后
**表只有一份**，两个消费方 import 同一个对象。

## 为什么要按"存在的文件"求和，而不是写死两份之和

历史上 `data/standards/production/security_standards.json` **未入库**（属 issue #48），
于是 fresh checkout（CI）只有 java 那一份，把下界写成两份之和会让断言在本机绿、在 CI 红，
且报错措辞指向"装载链路没读库文件"——与真因（测试要了一份仓库里没有的文件）毫无关系。
#48 选方案 A 后两份都已入库，该分歧消失；**保留动态求和**是为了对"任何一份意外缺失"
仍 fail-loud（求和现恒为 183 = 143 + 40），而不是把一个魔数当成契约。

## 为什么守卫用 `pytest.fail` 而不是 `assert`

`assert` 在 `python -O` 下会被**整条剥离**，守卫会静默消失、下界退化成 0，
于是"空集合恒真"这一最需要防的形态反而在最需要它的运行方式下失效
（Delphi architecture 专家第 1 轮指出）。故本文件的守卫（含 `load_provenance`）
一律用 `pytest.fail`，它不受 `-O` 影响。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"

#: 条数下界（防"解析退化产出 5 条"式静默缩水，与 #7 的 rules=0 同形状）。
#:
#: ✅ **#63（2026-10-06）起这里不再是"留余量"，而是出处清单登记的实测入库条数**：
#:    java 143 / security 40。理由 —— 余量正是 #63 的病灶本身（135 的下界盖住了
#:    "143 → 132" 的 11 条缩水，谁重跑解析都不会报）。现在缩水由三件事夹住，
#:    下界不必也不该再留缝：
#:    ① 本下界 = 实测值（少一条即红）；
#:    ② `standards_provenance.json` 的 `shipped_count` 与磁盘 JSON 必须等（`load_provenance`）；
#:    ③ `python scripts/gen_standards_provenance.py --check` 判"入库 ⊇ 重跑"的成员差。
#:    规则**变多**（正常演进）时才需要动本表，且必须同时重生成清单，否则 ② 判红。
#:
#: ⚠️ **这是条数的唯一事实源**，测试文件都应 import 本对象，不要再抄一份。
MIN_RULES: dict[str, int] = {
    # #51 REQ-6（v0.8.0）：人工拟定的数据库设计规范，实测入库条数（非余量）。
    # 与 database_design_online_all_standards.json 是两份不同的库：前者人工拟定、
    # 前缀 DB-；后者由在线规范库解析生成、前缀 DBDESIGN-<分册>。
    "database_design_standards.json": 12,
    "java_coding_standards.json": 143,
    "security_standards.json": 40,
    # 公司在线规范库（bookId=299）经 parse_online_standards.py 落库的各分册，
    # 全部为 online_pipeline 来源、100% 可由登记输入（online-source/docs/*.md）复现。
    # 2026-12-02：值一律按当日实测重写（此前 3 项是旧源文本时期的数字）。
    "android_coding_standards.json": 86,
    "android_java_coding_standards.json": 154,
    "cpp_coding_standards.json": 95,
    "database_design_online_all_standards.json": 329,
    "database_design_online_standards.json": 22,
    "database_ops_standards.json": 218,
    "devops_online_standards.json": 21,
    "elasticsearch_design_standards.json": 80,
    "es5_coding_standards.json": 122,
    "es6_coding_standards.json": 146,
    "framework_dev_standards.json": 35,
    "golang_coding_standards.json": 70,
    "international_platform_standards.json": 25,
    "ios_coding_standards.json": 151,
    "java_online_coding_standards.json": 143,
    "java_runtime_standards.json": 19,
    "python_coding_standards.json": 73,
    "react_coding_standards.json": 60,
    "rn_coding_standards.json": 48,
    "security_online_standards.json": 9,
    "sql_development_standards.json": 204,
    "vue_coding_standards.json": 40,
}

#: #63 的出处清单（由 `scripts/gen_standards_provenance.py --write` 生成）。
#: 文件名**故意不匹配** `*_standards.json`，因此不会进 `production_files()` 的枚举面。
PROVENANCE_FILE = PRODUCTION_DIR / "standards_provenance.json"


def load_provenance() -> dict[str, Any]:
    """读出处清单；**缺失即 `pytest.fail`**，不返回空 dict。

    消费它的断言全是"遍历清单条目"式的，清单不在 ⇒ 空集合恒真 ⇒ 最需要报警的时候恰好假绿
    （#37/#45 反复同形）。故这里 fail-loud，并把下一步动作写在消息里。
    """
    if not PROVENANCE_FILE.is_file():
        pytest.fail(
            f"出处清单缺失：{PROVENANCE_FILE}。规范库'哪些规则可复现'的取证面因此无人看管——"
            "生成：python scripts/gen_standards_provenance.py --write"
        )
    loaded: dict[str, Any] = json.loads(PROVENANCE_FILE.read_text(encoding="utf-8"))
    return loaded


def provenance_entry(name: str) -> dict[str, Any]:
    """按文件名取清单条目；条目不在即失败（清单换了命名要显式改这里）。"""
    files = load_provenance().get("files", {})
    if name not in files:
        pytest.fail(
            f"出处清单里没有 {name} 的条目（实测条目={sorted(files)}）"
            "⇒ 要么该文件不在复核面内，要么清单需要重新生成"
        )
    entry: dict[str, Any] = files[name]
    return entry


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

    ## 为什么仍不写死 183

    Delphi feasibility 专家曾指出"本机 170 / CI 135"的环境分歧；#48 方案 A 把两份都
    入库后该分歧已消失（两份都在索引里 ⇒ 求和恒为 183）。保留动态求和的理由变了，但结论没变：
    - 写死 183 ⇒ 任何一份被误删时，报错会指向"条数不够"，而真因是"文件不在"；
    - 动态求和 + `test_production_files_exist` 点名每份文件 ⇒ 两种塌法各报各的。

    注意 `MIN_RULES` 自 #63 起是**实测值**（不再是余量），所以这个和同时是"当前
    工作区里这几份文件应含的条数"——少一条就红，正是本函数要的效果。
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
