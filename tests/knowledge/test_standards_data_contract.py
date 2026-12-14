"""#37：规范链路的锁面 —— 入库的那 183 条规范数据、解析脚本、StandardsMatcher。

## 病灶（issue #37 原文，本文件逐条给判据）

真正在跑的规范链路是
`scripts/parse_standards.py` → `data/standards/production/*.json`
→ `StandardsManager` → `ViolationDetector` / `StandardsMatcher`，
但它有**两个无人看管的面**：

1. **production JSON 从不被测试加载**：`git grep "data/standards" -- tests/` 零命中；
   `tests/knowledge/conftest.py` 的 `standards_data_dir` 在 `tmp_path` 下**自己手写**
   两份 mock JSON，`StandardsManager` 的测试全读那份手工数据。于是仓库里真实存在、
   真正会被 production 优先策略选中的 183 条规则**一次都没被任何测试加载过**。
2. `scripts/parse_standards.py` 与 `StandardsMatcher` 都**零专属测试**。

判据（issue 原文 §"建议方案"第 4 条）：**任何"手工跑一次生成、结果入库"的产物，
都必须有一个读入库那份的测试，而不是读 fixture 复刻品。**

## 本文件实测到的额外结论（比 issue 原文更严重，已在契约测试里钉住）

**入库的 `java_coding_standards.json` 无法由当前 `parse_standards.py` 从
`docs/规范库内容.txt` 复现**——重跑解析得到 **132** 条，入库那份是 **143** 条：

- **11 条只在入库 JSON 里存在**（`J00001601`、`J00007601`、`J000128`~`J000136`），
  它们的 id 在源文本里**完全搜不到**（`git grep J000128` 只命中该 JSON 自己）；
- 其余规则**内容漂移**（如 `J000025` 入库标题 `避免Random实例被多线程使⽤`，
  重跑得 `避免 Random 实例被多线程使⽤`）；
- 成因是**源文本 2026-03-06 提交（`41e8659`）晚于生成它的脚本与 JSON
  （均为 2026-07-26 的 `cd0148b`）**，且此后源文本又演进过。⇒ 入库数据是**旧快照**。

**处置边界**：本任务**不重跑解析、不改入库数据**（重跑会静默删掉那 11 条已入库规则，
那是数据决策不是测试决策）。本文件的作用是把这个分歧**变成可判假的事实**：
`test_committed_java_superset_of_reparse` 用**方向性**断言（入库 ⊇ 重跑 的 id 集合）
钉住"不许静默缩水"。

**#63（2026-10-06）之后分歧的账本搬了家**：那 11 条**逐条理由**、入库/重跑条数、
字段漂移分类，都在 `data/standards/production/standards_provenance.json` 里（由
`scripts/gen_standards_provenance.py` 生成）。本文件因此**不再自带** `ORPHANED_JAVA_RULE_IDS`
一类常量，而是从清单取、并**当场重算核对**（`TestCommittedDataMatchesReparse`）——
清单自己说"143 条里有 11 条复现不出"不够，得有测试去复算它说没说实话。
清单这一面的锁在 `test_standards_provenance.py`。

## 跟踪面（#48 方案 A 之后已更新）

issue 原文说 `git ls-files data/standards` 只跟踪 `production/java_coding_standards.json`
一个文件——那是 **#48 修复前**的状态。**#48 选方案 A 后两份都入库并随 wheel 分发**，
故现在两份都在索引里（由 `test_standards_packaging.py::TestStandardsAreTracked` 锁）。
本文件仍对两份采用"存在则必须满足契约"的判据——该判据对"已跟踪且必须在场"同样成立，
且对任何一份意外缺失都 fail-loud，比写死魔数下界更稳。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.knowledge.conftest import (
    HAS_TRACKED_STANDARDS,
    SKIP_REASON_REAL_STANDARDS,
)
from tests.knowledge.standards_fixtures import (
    MIN_RULES as _MIN_RULES,
)
from tests.knowledge.standards_fixtures import (
    TRACKED_PRODUCTION_FILE,
    UNTRACKED_PRODUCTION_FILE,
    expected_min_rules,
    provenance_entry,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"
PARSE_SCRIPT = REPO_ROOT / "scripts" / "parse_standards.py"

# 契约字段（#37 取证：id/category/subcategory/title/content/level/code/examples）
REQUIRED_FIELDS = (
    "id",
    "category",
    "subcategory",
    "title",
    "content",
    "level",
    "code",
    "examples",
)
VALID_LEVELS = {"强制", "推荐"}

# 条数下界：**唯一事实源**在 `standards_fixtures.MIN_RULES`（本文件与
# `test_standards_matcher.py` 共用一份；原先两处各写一份，属双写漂移，Delphi 三位专家
# 各自指出过）。此处只做 re-export，方便本文件内既有引用与判据可读。
MIN_RULES = _MIN_RULES

# #63（2026-10-06）：那 11 条孤儿、入库条数与重跑条数**不再由本文件抄写**，
# 一律取自出处清单 `data/standards/production/standards_provenance.json`
# （由 `scripts/gen_standards_provenance.py` 生成）。原先这里是三个硬编码常量，
# 与清单说的是同一件事却说两遍 ⇒ 清单更新而本文件不动时，本文件的断言会**继续通过**
# 并替陈旧数字作证（本仓在 `fail_under`/`MIN_RULES` 上反复踩过同形坑）。
JAVA_RULES_FILE = "java_coding_standards.json"
GENERATOR_HINT = "scripts/gen_standards_provenance.py"


def _java_provenance() -> dict[str, Any]:
    return provenance_entry(JAVA_RULES_FILE)


def orphaned_java_rule_ids() -> frozenset[str]:
    """入库有、登记输入复现不出的那批 id（= 清单的 `shipped_only` 键）。"""
    return frozenset(_java_provenance()["shipped_only"])


def _load_module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, f"无法加载 {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _single_field_offences(label: str, field: str, rule: dict[str, Any]) -> list[str]:
    """判单条规则的单个必需字段，返回违规描述（空列表 = 该字段合格）。

    字段只有三种形态：`examples` 只判类型（允许空列表）、其余必须是非空字符串、
    缺失单独成一类。拆出本函数是为了让 `_rule_offences` 只遍历字段、不承载分支，
    契约的每一层判断都能一眼读完。
    """
    if field not in rule:
        return [f"{label} 缺字段 {field!r}"]
    value = rule[field]
    if field == "examples":
        # `examples` 允许为空列表（见测试 docstring），只判类型不判非空
        assert isinstance(value, list), f"{label} 的 examples 不是列表"
        return []
    if not isinstance(value, str) or not value.strip():
        return [f"{label} 的 {field!r} 为空/非字符串：{value!r}"]
    return []


def _rule_offences(name: str, index: int, rule: dict[str, Any]) -> list[str]:
    """逐字段判一条规则是否破了必备字段契约（返回违规描述，空列表 = 合格）。

    抽成独立函数是因为"缺字段 → 跳过 / `examples` 只判类型 / 其余必须是非空字符串"
    是三层嵌套判断；留在测试里会让读取用的 `if` 与判红的 `if` 混在一处，
    CCN 也随之堆叠。这里只负责遍历字段并把单字段判据交给 `_single_field_offences`。
    """
    label = f"{name}[{index}] id={rule.get('id')!r}"
    offenders: list[str] = []
    for field in REQUIRED_FIELDS:
        offenders.extend(_single_field_offences(label, field, rule))
    return offenders


def _duplicate_ids(ids: list[Any]) -> list[Any]:
    return sorted({rule_id for rule_id in ids if ids.count(rule_id) > 1})


def _id_code_mismatch(rules: list[dict[str, Any]]) -> list[tuple[Any, Any]]:
    return [(r.get("id"), r.get("code")) for r in rules if r.get("id") != r.get("code")]


def _git_ls_files(pattern: str) -> list[str]:
    proc = subprocess.run(  # noqa: S603
        ["git", "ls-files", pattern],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, f"git ls-files 失败：{proc.stderr}"
    return [ln for ln in proc.stdout.splitlines() if ln.strip()]


def _production_files() -> list[Path]:
    return sorted(PRODUCTION_DIR.glob("*_standards.json"))


def _expected_min_rules() -> int:
    """当前工作区**实际存在**的那几份文件的下界之和（口径见 `standards_fixtures`）。

    抽到 `standards_fixtures` 是因为 `test_standards_matcher.py` 要用同一套判据 ——
    原先两处各写一份 `MIN_RULES`，Delphi 评审三位专家各自指出那是双写漂移隐患。
    """
    return expected_min_rules()


@pytest.fixture(scope="module")
def standards_files() -> dict[str, dict[str, Any]]:
    files = _production_files()
    assert files, f"找不到任何 production 规范文件：{PRODUCTION_DIR}"
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in files}


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS + "（本组断言真实库的契约与入库状态，公开仓里前提不成立）",
)
class TestProductionDataContract:
    """AC1：对**入库的那份** `data/standards/production/*.json` 做数据契约断言。"""

    def test_production_files_exist(self, standards_files: dict[str, dict[str, Any]]) -> None:
        """非空性守卫：枚举面被掏空时，后面所有断言都会"空集合恒真"地假绿。

        ⚠️ 判据**不是**"≥2 份"（2026-10-03 CI 实测纠正）：`security_standards.json`
        未入库（属 #48，见模块 docstring「跟踪面」），fresh checkout 上恒只有 java 一份。
        要求 2 份等于**要求一份仓库里没有的文件** ⇒ 本机绿、CI 红，且红的原因与代码无关。
        现按 docstring 已声明的口径分开判：**入库那份必须存在**，未跟踪那份**存在则必须合格**。
        """
        present = {p.name for p in _production_files()}

        # ① **点名**入库那份必须真的在（不是"随便有一份 tracked 就算过"）。
        #    Delphi architecture 专家第 1 轮指出：只判 `tracked_names` 非空的话，
        #    java 那份被删、只剩别的 tracked 文件时这条仍会通过，而证据面其实已塌。
        #    判据用 `git ls-files` 而不是 `Path.exists()` —— 工作区残留能让
        #    "本机绿、fresh checkout 红"（本仓已在 EXCLUDE_FILES 上踩过一次）。
        #    ⚠️ 枚举面按 `*_standards.json`，不是 `*.json`：#63 起 production 目录里
        #    还有一份**审计产物** `standards_provenance.json`，它不是规则库、也不该被
        #    契约断言覆盖（`StandardsManager` 与 `production_files()` 同样按该 glob 枚举）。
        tracked_names = {
            Path(p).name for p in _git_ls_files("data/standards/production/*_standards.json")
        }
        assert TRACKED_PRODUCTION_FILE in tracked_names, (
            f"{TRACKED_PRODUCTION_FILE} 不在 git 索引里（实测索引面={sorted(tracked_names)}）。"
            "它是 production 规范库里**唯一入库**的那份，缺了它本文件的取证面就不成立"
        )
        missing = tracked_names - present
        assert not missing, (
            f"git 索引里有但工作区读不到：{sorted(missing)}。"
            "这会让所有契约断言在「读不到就 no-op」的形态下静默通过"
        )

        # ② 未跟踪那份若存在，它**实际被契约断言覆盖过**才算过。
        #    Delphi feasibility 专家第 1 轮指出：原写法 `assert name in present` 与
        #    `present` 出自同一个 glob ⇒ **近乎同义反复**，证明不了任何事。
        #    真正要证的是"它进了 `standards_files` 这个取证面"，故改为比对 fixture 的键。
        if (PRODUCTION_DIR / UNTRACKED_PRODUCTION_FILE).exists():
            assert UNTRACKED_PRODUCTION_FILE in standards_files, (
                f"{UNTRACKED_PRODUCTION_FILE} 在工作区存在，却没有进入契约取证的 fixture"
                f"（fixture 键={sorted(standards_files)}）——"
                "即它被排除在下面所有字段/条数断言之外，等于豁免"
            )
            assert standards_files[UNTRACKED_PRODUCTION_FILE]["rules"], (
                f"{UNTRACKED_PRODUCTION_FILE} 的 rules 为空——静默缩水的第一种形态"
            )

    def test_top_level_shape(self, standards_files: dict[str, dict[str, Any]]) -> None:
        for name, data in standards_files.items():
            assert isinstance(data, dict), f"{name} 顶层不是对象"
            for key in ("version", "category", "name", "rules"):
                assert key in data, f"{name} 缺少顶层键 {key!r}"
            assert data["category"], f"{name} 的 category 为空"
            assert isinstance(data["rules"], list), f"{name} 的 rules 不是列表"
            assert data["rules"], f"{name} 的 rules 为空——静默缩水的第一种形态"

    def test_rule_count_meets_threshold(self, standards_files: dict[str, dict[str, Any]]) -> None:
        """AC1④：条数不低于阈值（防解析退化式静默缩水）。"""
        for name, data in standards_files.items():
            if name not in MIN_RULES:
                continue
            count = len(data["rules"])
            assert count >= MIN_RULES[name], (
                f"{name} 只剩 {count} 条（下界 {MIN_RULES[name]}）——"
                "这是解析退化/数据被截断的形态，不是正常演进"
            )

    def test_required_fields_present_and_non_empty(
        self, standards_files: dict[str, dict[str, Any]]
    ) -> None:
        """AC1①：必备字段齐全且非空。

        `examples` 是**允许为空列表**的（实测 183 条全是 `[]`）——它是可选例证，
        不是规则本体。除此之外任何一个字段缺失/空串都判红。
        """
        offenders: list[str] = []
        for name, data in standards_files.items():
            for i, rule in enumerate(data["rules"]):
                offenders.extend(_rule_offences(name, i, rule))
        assert not offenders, "production 规范数据契约破损：\n" + "\n".join(offenders[:40])

    def test_level_is_in_whitelist(self, standards_files: dict[str, dict[str, Any]]) -> None:
        """AC1②：`level ∈ {强制, 推荐}`。

        为什么这条必须有：`StandardsManager._load_category_file` 用
        `rule_data.get("level", "推荐")` 兜底 ⇒ **字段名写错或值写错不会报错，
        只会静默降级成"推荐"**，而"强制/推荐"在报告里是不同分量。
        """
        offenders: list[str] = []
        for name, data in standards_files.items():
            for rule in data["rules"]:
                if rule.get("level") not in VALID_LEVELS:
                    offenders.append(f"{name} id={rule.get('id')!r} level={rule.get('level')!r}")
        assert not offenders, (
            "以下规则的 level 不在白名单 "
            f"{sorted(VALID_LEVELS)} 内（会被静默降级成'推荐'）：\n" + "\n".join(offenders[:40])
        )

    def test_ids_unique_and_match_code(self, standards_files: dict[str, dict[str, Any]]) -> None:
        """AC1③：`id` 唯一且与 `code` 一致。"""
        for name, data in standards_files.items():
            duplicates = _duplicate_ids([r.get("id") for r in data["rules"]])
            assert not duplicates, (
                f"{name} 里有重复 id：{duplicates[:10]}——"
                "重复 id 会让 StandardRule 索引互相覆盖，规则静默丢失"
            )
            mismatched = _id_code_mismatch(data["rules"])
            assert not mismatched, f"{name} 里 id 与 code 不一致：{mismatched[:10]}"

    def test_subcategory_and_category_non_empty(
        self, standards_files: dict[str, dict[str, Any]]
    ) -> None:
        """AC1④（形状面）：分节信息不得为空——`StandardsMatcher` 的召回文档会用到它。"""
        for name, data in standards_files.items():
            bad_sub = [
                r.get("id") for r in data["rules"] if not str(r.get("subcategory", "")).strip()
            ]
            assert not bad_sub, f"{name} 里 subcategory 为空的规则：{bad_sub[:10]}"


def _disk_rule_ids() -> set[str]:
    """磁盘上那批 production JSON 里的全部规则 id（= 装载面应当被比对的真值）。

    用两层推导式展平会各带一个 `if` 语境的嵌套，抽成显式循环后
    "逐文件读 → 逐规则取 id" 一眼可读，也让测试本体只剩断言。
    """
    ids: set[str] = set()
    for p in _production_files():
        data = json.loads(p.read_text(encoding="utf-8"))
        for rule in data["rules"]:
            ids.add(rule["id"])
    return ids


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestCommittedDataIsWhatTheChainActuallyLoads:
    """AC4：**读入库那份**（而不是 fixture 复刻品）才能真正锁住这条链路。"""

    def test_standards_manager_loads_committed_production_data(self) -> None:
        """默认 `StandardsManager()` 必须真的读到 production 那批规则。

        这是 issue #37 判据的原话落地：读**入库那份**。修复前测试面全读
        `tests/knowledge/conftest.py` 手写的 mock，这条链路对测试不可见。

        ⚠️ 下界按**工作区实际存在的文件**求和，不是写死 170：`security_standards.json`
        未入库（属 #48），fresh checkout 上只有 java 那份（135 条），写死 170 会
        在 CI 上以"装载链路没读库文件"的措辞报出一个**与装载链路无关**的错误。
        """
        from src.knowledge.manager import StandardsManager

        expected = _expected_min_rules()
        manager = StandardsManager(data_dir=PRODUCTION_DIR)
        assert manager.data_dir == PRODUCTION_DIR
        assert manager.rule_count >= expected - 10, (
            f"从 production 目录只装载了 {manager.rule_count} 条规则，"
            f"远低于**当前存在文件**的下界之和 {expected}——"
            "说明装载链路没有真的读入库文件"
        )
        # 逐条与磁盘 JSON 对齐（不是与 fixture 对齐）
        on_disk = _disk_rule_ids()
        categories = manager.get_all_categories()
        loaded: set[str] = set()
        for category in categories:
            loaded |= {r.id for r in category.rules}
        assert loaded == on_disk, (
            "StandardsManager 实际装载的 id 集合与磁盘 JSON 不一致："
            f"只装在管理器里={sorted(loaded - on_disk)[:5]}，只装在磁盘上={sorted(on_disk - loaded)[:5]}"
        )

    def test_default_data_dir_prefers_production(self) -> None:
        """无参构造必须优先 production（否则上面那条测的就不是产线路径）。"""
        from src.knowledge.manager import StandardsManager

        manager = StandardsManager()
        assert manager.data_dir.name == "production", (
            f"默认规范目录落在 {manager.data_dir}，不是 production——产线与测试读的不是同一份数据"
        )

    def test_level_passthrough_is_faithful(self) -> None:
        """`level` 必须**原样透传**：入库几个"强制"就装出几个，不许静默降级。"""
        from src.knowledge.manager import StandardsManager

        on_disk: dict[str, int] = {}
        for p in _production_files():
            data = json.loads(p.read_text(encoding="utf-8"))
            for rule in data["rules"]:
                on_disk[rule["level"]] = on_disk.get(rule["level"], 0) + 1
        manager = StandardsManager(data_dir=PRODUCTION_DIR)
        loaded = {str(level): len(manager.get_rules_by_level(str(level))) for level in on_disk}
        assert loaded == on_disk, (
            f"level 透传失真：磁盘 {on_disk} vs 装载 {loaded}——"
            "`_load_category_file` 的 `get('level', '推荐')` 兜底会把字段写错的规则静默降级"
        )


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestCommittedDataMatchesReparse:
    """把"入库数据 vs 重跑解析"的分歧变成**可判假**的事实。

    这是 issue #37 判据（"手工跑一次生成、结果入库的产物必须有测试读入库那份"）
    的延伸：#37 只要求"有测试读入库那份"，本组进一步要求**入库那份与生成它的脚本
    之间的关系是已知的**——否则下次谁重跑脚本，那批孤儿规则会安静消失。

    #63 之后"已知"两字有了落点：分歧的**逐条理由**在出处清单里（`shipped_only`），
    本组负责**当场重算并核对**清单说的是不是真的——只信清单就成了"自证清白"。
    """

    @staticmethod
    def _reparse_java_ids() -> set[str] | None:
        """真跑一次解析（不写盘），拿登记输入能复现出的 id 集合。

        返回 None 表示"源文本不在"——由调用方 skip，而不是默默拿空集合断言
        （空集合会让"入库 ⊇ 重跑"恒真，正是本仓最忌的假绿）。
        """
        source_txt = REPO_ROOT / "docs" / "规范库内容.txt"
        if not source_txt.exists():
            return None
        module = _load_module(PARSE_SCRIPT, "g6_parse_standards")
        lines = source_txt.read_text(encoding="utf-8").splitlines()
        return {str(r["id"]) for r in module.parse_java_standards(lines)["rules"]}

    @staticmethod
    def _committed_java_ids() -> set[str]:
        data = json.loads((PRODUCTION_DIR / JAVA_RULES_FILE).read_text(encoding="utf-8"))
        return {str(r["id"]) for r in data["rules"]}

    def test_committed_java_superset_of_reparse(self) -> None:
        """**方向性**断言：入库 ⊇ 重跑。重跑**不得**产出入库没有的 id。

        反向（入库有、重跑无）是**已知且已登记**的：见 `shipped_only`。
        """
        reparsed = self._reparse_java_ids()
        if reparsed is None:
            pytest.skip("规范库源文本不在工作区，无法复跑解析")
        committed = self._committed_java_ids()
        new_ids = reparsed - committed
        assert not new_ids, (
            f"重跑解析产出了入库 JSON 里没有的 id：{sorted(new_ids)[:10]}——"
            "说明入库数据已落后于源文本，且脚本会新增规则；"
            "重跑前必须先裁定这些新规则的归属（本任务按 #37 边界不重跑、不改数据）"
        )

    def test_orphaned_rules_are_registered_not_silently_lost(self) -> None:
        """那批孤儿必须①逐个有理由、②理由与**当场重算的差集**相符、③确实还在库里。

        这条是"防静默缩水"的承重测试：将来谁重跑 `parse_standards.py`，
        它会立刻报出少了哪些，而不是让规则数从 143 悄悄变成 132。
        ①② 分不开的话，"登记 11 条"这句话本身可以是陈旧的。
        """
        entry = _java_provenance()
        registered = orphaned_java_rule_ids()
        empty_reason = sorted(
            rid for rid, why in entry["shipped_only"].items() if not str(why).strip()
        )
        assert not empty_reason, (
            f"出处清单里这些入库独有规则没有理由：{empty_reason}——"
            f"复核来源并写进 {GENERATOR_HINT} 的 UNACCOUNTED_RULES（复核不了就写『来源未定位』）"
        )

        reparsed = self._reparse_java_ids()
        if reparsed is None:
            pytest.skip("规范库源文本不在工作区，无法复跑解析")
        committed = self._committed_java_ids()
        recomputed = frozenset(committed - reparsed)
        assert registered == recomputed, (
            f"清单登记的入库独有规则与当场重算不符：清单多={sorted(registered - recomputed)[:5]} "
            f"重算多={sorted(recomputed - registered)[:5]}——重跑 python {GENERATOR_HINT} --write"
        )
        lost = sorted(registered - committed)
        assert not lost, (
            f"登记为孤儿的规则已不在入库数据里：{lost}；"
            "若是有意删除，请同步重生成出处清单与 MIN_RULES"
        )

    def test_manifest_counts_match_reality(self) -> None:
        """清单的 `shipped_count`/`reparse_count` 必须等于**当场重算**，且差值恰为孤儿数。

        原写法是 `len(孤儿常量) == 入库常量 - 重跑常量`：三个数都由本文件自己抄写，
        等式恒真、等于没判（#63 AC3 要的是"实测稳定值"，不是自证的算术）。
        """
        entry = _java_provenance()
        committed = self._committed_java_ids()
        assert entry["shipped_count"] == len(committed), (
            f"清单记 shipped={entry['shipped_count']}，磁盘上实际 {len(committed)} 条 ⇒ 清单陈旧"
        )
        reparsed = self._reparse_java_ids()
        if reparsed is None:
            pytest.skip("规范库源文本不在工作区，无法复跑解析")
        assert entry["reparse_count"] == len(reparsed), (
            f"清单记 reparse={entry['reparse_count']}，当场重跑得 {len(reparsed)} 条"
            "⇒ 解析脚本或源文本变过，重跑 python " + GENERATOR_HINT + " --write"
        )
        assert len(orphaned_java_rule_ids()) == len(committed) - len(reparsed), (
            "「入库条数 - 重跑条数」与登记的孤儿数不等，说明分歧不止登记的那批"
        )


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS + "（本组断言真实库的契约与入库状态，公开仓里前提不成立）",
)
class TestTrackingSurfaceIsReflectedFaithfully:
    """跟踪面：issue 原文的过期描述已在模块 docstring 更正，此处**如实锁现状**。"""

    def test_java_json_is_tracked(self) -> None:
        tracked = _git_ls_files("data/standards")
        assert "data/standards/production/java_coding_standards.json" in tracked, (
            f"java 规范 JSON 不在 git 索引里：{tracked}"
        )

    def test_security_json_tracking_state_is_recorded(self) -> None:
        """#48 方案 A：security 那份现在**必须被跟踪**（随 wheel 分发的前提）。

        修复前它长期未跟踪，本测试只"如实记录状态"。#48 选方案 A 后它与 java 同等地位
        ⇒ 收紧为正向断言：文件在则必须在索引里；缺了就是分发面破了。
        （与 `test_standards_packaging.py::TestStandardsAreTracked` 双向呼应。）
        """
        tracked = set(_git_ls_files("data/standards"))
        path = "data/standards/production/security_standards.json"
        exists = (REPO_ROOT / path).exists()
        if not exists:
            # 工作区里连文件都没有 ⇒ 本测试无从核对跟踪状态；这是环境异常，
            # 由 test_standards_packaging.py::TestStandardsAreTracked 判红（它不依赖文件存在）。
            pytest.skip("工作区无此文件——缺失的判红在 packaging 测试，不在这里")
        assert path in tracked, (
            f"{path} 在工作区却不在 git 索引 ⇒ #48 方案 A 的 wheel 分发会缺这份规范"
        )
        assert (REPO_ROOT / path).read_text(encoding="utf-8").strip(), f"{path} 为空——静默缩水"


class TestParseStandardsScriptSlices:
    """AC2：`parse_standards.py` 的切片级单测（喂小段文本，锁切分结果）。"""

    @pytest.fixture(scope="class")
    def parser(self) -> Any:
        return _load_module(PARSE_SCRIPT, "g6_parse_standards_units")

    def test_rule_line_is_parsed_with_id_level_and_title(self, parser: Any) -> None:
        lines = [
            "2.4. 异常处理",
            "2.4.1. 【J000001 】强制：捕获异常后必须处理",
            "说明：不能空 catch。",
        ]
        data = parser.parse_java_standards(lines)
        assert len(data["rules"]) == 1
        rule = data["rules"][0]
        assert rule["id"] == "J000001"
        assert rule["level"] == "强制"
        assert rule["code"] == rule["id"], "code 必须与 id 一致"
        assert rule["title"] == "捕获异常后必须处理"
        assert rule["subcategory"] == "异常处理", "2.4 应映射到'异常处理'"
        assert rule["content"], "content 不得为空（回落为 title）"

    def test_recommended_level_is_recognised(self, parser: Any) -> None:
        lines = ["2.1. 集合处理", "2.1.1. 【J000010 】推荐：指定集合初始大小"]
        rule = parser.parse_java_standards(lines)["rules"][0]
        assert rule["level"] == "推荐"

    def test_multiline_title_is_joined(self, parser: Any) -> None:
        """跨行标题拼接（PDF 硬换行截断）——`_join_multiline_title` 的核心行为。"""
        lines = [
            "2.2. 并发处理",
            "2.2.1. 【J000014 】强制：单例对象必须保证线程安全，",
            "为单例复用提供保障",
        ]
        rule = parser.parse_java_standards(lines)["rules"][0]
        assert "为单例复用提供保障" in rule["title"], (
            f"跨行标题未拼接（PDF 硬换行截断）：{rule['title']!r}"
        )

    def test_continuation_starter_line_is_joined(self, parser: Any) -> None:
        """续行起始字符（`为`/`了`/`的`…）触发的拼接分支。"""
        lines = [
            "2.3. 控制语句",
            "2.3.1. 【J000020 】强制：必须作",
            "为单例复用",
        ]
        rule = parser.parse_java_standards(lines)["rules"][0]
        assert "为单例复用" in rule["title"], f"续行拼接失效：{rule['title']!r}"

    def test_compatibility_character_tool_line_is_a_break(self, parser: Any) -> None:
        """兼容字符 `检查⼯具`（U+2F00 区）必须被当成正文分界，不得拼进标题。

        这是 issue #37 原文点名的形态：PDF 提取文本里 `工` 可能落在 CJK 兼容区，
        若只匹配 `检查工具` 会漏。
        """
        lines = [
            "2.4. 异常处理",
            "2.4.1. 【J000002 】强制：禁止吞掉异常，",
            "检查⼯具：SonarQube",
        ]
        rule = parser.parse_java_standards(lines)["rules"][0]
        assert "检查" not in rule["title"], (
            f"兼容字符 `检查⼯具` 未被识别为分界行，被拼进了标题：{rule['title']!r}"
        )

    def test_duplicate_rule_id_is_deduplicated(self, parser: Any) -> None:
        lines = [
            "2.1. 集合处理",
            "2.1.1. 【J000010 】强制：第一条",
            "2.1.11. 【J000010 】强制：同一条重复出现",
        ]
        rules = parser.parse_java_standards(lines)["rules"]
        assert len(rules) == 1, f"重复 id 未被去重：{[r['id'] for r in rules]}"

    def test_unknown_subsection_falls_back(self, parser: Any) -> None:
        """未在 `SUBSECTION_MAP` 里的分节不得抛异常，且 subcategory 有确定值。"""
        lines = ["2.9. 未知分节", "2.9.1. 【J000099 】强制：某条规则"]
        rules = parser.parse_java_standards(lines)["rules"]
        assert len(rules) == 1
        assert rules[0]["subcategory"], "subcategory 不得为空字符串"

    def test_empty_input_yields_empty_rules(self, parser: Any) -> None:
        data = parser.parse_java_standards([])
        assert data["rules"] == []
        assert data["category"] == "java_coding"

    def test_security_rule_numbering_is_sequential(self, parser: Any) -> None:
        """安全篇的 `SEC-J%05d` 编号必须连续，且 level 恒为"强制"。"""
        lines = [
            "前言/目录（让 '5. 数据校验' 不落在下标 0，见下一条测试）",
            "5. 数据校验",
            "5.1. 校验跨信任边界传递的不可信数据",
            "说明：所有外部输入都要校验。",
            "5.2. 禁止直接使用不可信数据拼接 SQL",
            "说明：使用参数化查询。",
        ]
        data = parser.parse_security_standards(lines)
        assert len(data["rules"]) == 2, f"安全篇切片解析条数异常：{len(data['rules'])}"
        assert [r["id"] for r in data["rules"]] == ["SEC-J00001", "SEC-J00002"]
        assert all(r["level"] == "强制" for r in data["rules"])
        assert all(r["category"] == "security" for r in data["rules"])

    def test_security_marker_at_line_zero_is_lost(self, parser: Any) -> None:
        """**已修复：哨兵不再用 `0` 兼作"未找到"（issue #55）**。

        原缺陷：`parse_security_standards` 用 `start_idx = 0` 同时表示"初值"与"未找到"，
        当 `"5. 数据校验"` 恰好落在下标 0 时，会被随后的 `if start_idx == 0:` 回退分支
        当成"没找到"，整段安全篇**静默解析成 0 条规则**（返回结构合法但 rules 为空）。

        现哨兵改用定义域之外的值（`None`），下标 0 是合法命中。本条改为**正向断言**：
        标记落在下标 0 也必须解析出规则（修复前必红）。反向：找不到标记仍返回空结构。
        """
        lines = [
            "5. 数据校验",
            "5.1. 校验跨信任边界传递的不可信数据",
            "说明：所有外部输入都要校验。",
            "5.2. 禁止直接使用不可信数据拼接 SQL",
            "说明：使用参数化查询。",
        ]
        data = parser.parse_security_standards(lines)
        assert len(data["rules"]) == 2, (
            "安全章节标记落在下标 0 时必须解析出规则（修复前这里会静默得到空列表）"
        )
        assert [r["id"] for r in data["rules"]] == ["SEC-J00001", "SEC-J00002"]
        assert data["category"] == "security"

    def test_real_source_places_security_marker_off_line_zero(self, parser: Any) -> None:
        """上一条缺陷之所以**当前不生效**的承重事实：真实源文本的标记不在下标 0。

        这条把"产线为何没炸"钉成可判假的事实——一旦源文本被裁剪/重排到让
        `"5. 数据校验"` 顶到第 0 行，安全篇 40 条会**静默归零**，此测试会先红。
        """
        source = REPO_ROOT / "docs" / "规范库内容.txt"
        if not source.exists():
            pytest.skip("规范库源文本不在工作区")
        lines = source.read_text(encoding="utf-8").splitlines()
        hits = [i for i, ln in enumerate(lines) if ln.strip() == "5. 数据校验"]
        assert hits, "源文本里找不到 '5. 数据校验' 标记——安全篇解析会整体回退"
        assert hits[0] != 0, (
            "'5. 数据校验' 落在下标 0 ⇒ 触发 `start_idx = 0` 哨兵缺陷，"
            "安全篇 40 条会被静默解析成 0 条"
        )

    def test_security_without_section_marker_returns_empty(self, parser: Any) -> None:
        """找不到 "5. 数据校验" 时必须返回**空 rules 的结构**而不是抛异常。"""
        data = parser.parse_security_standards(["一些无关文本"])
        assert data["rules"] == []
        assert data["category"] == "security"

    def test_main_writes_both_files_to_given_dir(self, parser: Any, tmp_path: Path) -> None:
        """`main()` 的落盘行为：`--output-dir` 生效、两份文件都写出（AC2 的端到端面）。

        用 `monkeypatch` 改 `sys.argv` 而不是起子进程——`main()` 只读 argparse
        与两个输出路径，进程内调用即可覆盖，且不必依赖仓库外文件。
        """
        import sys as _sys

        from pytest import MonkeyPatch

        mp = MonkeyPatch()
        try:
            source = REPO_ROOT / "docs" / "规范库内容.txt"
            if not source.exists():
                pytest.skip("规范库源文本不在工作区")
            mp.setattr(
                _sys,
                "argv",
                ["parse_standards.py", "--input", str(source), "--output-dir", str(tmp_path)],
            )
            parser.main()
        finally:
            mp.undo()
        java_out = tmp_path / "java_coding_standards.json"
        sec_out = tmp_path / "security_standards.json"
        assert java_out.exists(), "main() 未写出 java_coding_standards.json"
        assert sec_out.exists(), "main() 未写出 security_standards.json"
        java = json.loads(java_out.read_text(encoding="utf-8"))
        # 与**同一次进程内解析**比，而不是和一个抄在文件里的数字比：抄的数字（曾是 132）
        # 只会随着解析器演进变成一句过期的断言，而"CLI 落盘 == 函数产出"才是这条要锁的口径。
        in_process = parser.parse_java_standards(
            (REPO_ROOT / "docs" / "规范库内容.txt").read_text(encoding="utf-8").splitlines()
        )
        assert len(java["rules"]) == len(in_process["rules"]), (
            f"main() 落盘 {len(java['rules'])} 条，进程内解析得 {len(in_process['rules'])} 条"
            "——落盘口径与函数产出不一致（清单登记的 reparse_count 另有测试核对）"
        )

    def test_main_skip_security_keeps_java_only(self, parser: Any, tmp_path: Path) -> None:
        import sys as _sys

        from pytest import MonkeyPatch

        source = REPO_ROOT / "docs" / "规范库内容.txt"
        if not source.exists():
            pytest.skip("规范库源文本不在工作区")
        mp = MonkeyPatch()
        try:
            mp.setattr(
                _sys,
                "argv",
                [
                    "parse_standards.py",
                    "--input",
                    str(source),
                    "--output-dir",
                    str(tmp_path),
                    "--skip-security",
                ],
            )
            parser.main()
        finally:
            mp.undo()
        assert (tmp_path / "java_coding_standards.json").exists()
        assert not (tmp_path / "security_standards.json").exists(), (
            "--skip-security 仍写出了安全篇（会覆盖现有数据）"
        )

    def test_main_missing_input_returns_without_writing(self, parser: Any, tmp_path: Path) -> None:
        import sys as _sys

        from pytest import MonkeyPatch

        mp = MonkeyPatch()
        try:
            mp.setattr(
                _sys,
                "argv",
                [
                    "parse_standards.py",
                    "--input",
                    str(tmp_path / "nope.txt"),
                    "--output-dir",
                    str(tmp_path),
                ],
            )
            parser.main()
        finally:
            mp.undo()
        assert not list(tmp_path.glob("*_standards.json")), "输入缺失时仍写出了文件"
