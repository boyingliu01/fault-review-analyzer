"""database_design 规范面（#51 REQ-6，v0.8.0）：结构/枚举对齐/装载/候选集/出处/跟踪。

锁五件事：
1. `data/standards/production/database_design_standards.json` ≥10 条，rule ID
   前缀 `DB-`，文件 category 对齐 `src/core/models.py` 的 database_design 常量
   （VIOLATION_CATEGORIES["database_design"]）；
2. 每条规则的 `applies_to` ⊆ `SqlStatementCategory` 11 枚举全集（R-10：防装饰性规则）；
3. `StandardsManager` 实际加载后 database_design 类目存在，且规则进
   `StandardsMatcher` 的召回候选集（关键词降级路径，离线可判）；
4. `standards_provenance.json` 有该文件的 hand_authored 条目（来源=内部平台开放API文档
   + 人工拟定）且条数与磁盘一致；
5. 文件在 git 索引里（wheel 打包前提；wheel 内容断言在 test_standards_packaging.py，
   经共享 STANDARDS_JSONS 参数化覆盖本文件）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.analysis.sql_change_analyzer import SqlStatementCategory
from src.core.models import VIOLATION_CATEGORIES
from tests.knowledge.conftest import (
    HAS_TRACKED_STANDARDS,
    SKIP_REASON_REAL_STANDARDS,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"
DB_STANDARDS = PRODUCTION_DIR / "database_design_standards.json"
PROVENANCE = PRODUCTION_DIR / "standards_provenance.json"

#: rule ID 前缀（对齐 database_design 类目的编号约定；security 用 SEC-J*，本类目用 DB-*）
DB_ID_PREFIX = "DB-"

MIN_RULES = 10

ENUM_UNIVERSE = {category.value for category in SqlStatementCategory}


@pytest.fixture(scope="module")
def db_standards() -> dict[str, Any]:
    assert DB_STANDARDS.is_file(), f"规范文件缺失：{DB_STANDARDS}"
    return json.loads(DB_STANDARDS.read_text(encoding="utf-8"))


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestFileStructure:
    # @test REQ-51-6 数据库模型变更证据（#51/#69）
    # @covers AC-51-7-1
    def test_category_aligns_with_core_constant(self, db_standards: dict[str, Any]) -> None:
        assert db_standards["category"] == "database_design"
        assert "database_design" in VIOLATION_CATEGORIES, (
            "src/core/models.py 的 VIOLATION_CATEGORIES 缺 database_design 常量"
        )

    def test_at_least_ten_rules(self, db_standards: dict[str, Any]) -> None:
        assert len(db_standards["rules"]) >= MIN_RULES

    def test_rule_ids_share_database_design_prefix(self, db_standards: dict[str, Any]) -> None:
        offenders = [r["id"] for r in db_standards["rules"] if not r["id"].startswith(DB_ID_PREFIX)]
        assert not offenders, f"以下规则 ID 不带 {DB_ID_PREFIX} 前缀：{offenders}"

    def test_applies_to_within_enum_universe(self, db_standards: dict[str, Any]) -> None:
        """R-10：applies_to 取值 ⊆ 解析器 11 枚举全集，防装饰性规则。"""
        offenders: list[str] = []
        for rule in db_standards["rules"]:
            applies = rule.get("applies_to")
            if not isinstance(applies, list) or not applies:
                offenders.append(f"{rule['id']}: applies_to 缺失或为空")
                continue
            unknown = set(applies) - ENUM_UNIVERSE
            if unknown:
                offenders.append(f"{rule['id']}: 越界类别 {sorted(unknown)}")
        assert not offenders, "applies_to 对齐断言失败：\n" + "\n".join(offenders)

    def test_applies_to_cover_expected_categories(self, db_standards: dict[str, Any]) -> None:
        """设计 §3.4 点名的类目（字段/长度变更、非空/默认值、索引、回滚配对、存量兼容）
        至少各有一条规则引用。"""
        covered = {a for r in db_standards["rules"] for a in r.get("applies_to", [])}
        for required in (
            "alter_type",
            "modify_column",
            "add_column",
            "create_index",
            "update_backfill",
            "drop_table",
        ):
            assert required in covered, f"没有规则引用解析器类别 {required}"


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestLoaderAndMatcher:
    """StandardsManager 实际加载（读 production 那份，非 fixture 复刻品）。"""

    @pytest.fixture(scope="class")
    def manager(self) -> Any:
        from src.knowledge.manager import StandardsManager

        return StandardsManager(data_dir=PRODUCTION_DIR)

    def test_database_design_category_loaded(self, manager: Any) -> None:
        category = manager.load_category("database_design")
        assert category is not None, "StandardsManager 未加载 database_design 类目"
        assert len(category.rules) >= MIN_RULES

    def test_rules_enter_matcher_candidate_set(self, manager: Any) -> None:
        """规范匹配召回的候选集由 get_all_categories() 展开而来——
        database_design 规则必须在其中（离线关键词路径可判）。"""
        import asyncio

        from src.analysis.standards_matcher import StandardsMatcher

        matcher = StandardsMatcher(standards_manager=manager)
        candidates, _recall_mode = asyncio.run(
            matcher._retrieve_candidates("数据库字段类型变更 收窄 默认值 回填")
        )
        assert candidates, "召回候选集为空"
        db_candidates = [c for c in candidates if c.category == "database_design"]
        assert db_candidates, (
            f"database_design 规则未进 StandardsMatcher 候选集"
            f"（候选类别={sorted({c.category for c in candidates})}）"
        )


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS + "（本组读的是真实库的出处清单，公开仓不含该文件）",
)
class TestProvenanceEntry:
    def test_provenance_registered_as_hand_authored(self, db_standards: dict[str, Any]) -> None:
        assert PROVENANCE.is_file(), f"出处清单缺失：{PROVENANCE}"
        provenance = json.loads(PROVENANCE.read_text(encoding="utf-8"))
        entry = provenance["files"].get("database_design_standards.json")
        assert entry is not None, (
            f"出处清单缺 database_design_standards.json 条目（现有={sorted(provenance['files'])}）"
        )
        assert entry["origin"] == "hand_authored"
        assert "内部平台开放API文档" in entry["source"], entry["source"]
        assert "人工拟定" in entry["source"], entry["source"]
        assert entry["shipped_count"] == len(db_standards["rules"]), "清单条数与磁盘不一致"


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS + '（公开仓里规范库不入库，故无"是否被跟踪"可言）',
)
def test_file_is_git_tracked() -> None:
    proc = subprocess.run(  # noqa: S603
        [
            "git",
            "ls-files",
            "--error-unmatch",
            "--",
            "data/standards/production/database_design_standards.json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        "database_design_standards.json 不在 git 索引 ⇒ wheel 打包会缺这份规范"
        "（打包断言见 test_standards_packaging.py 的共享 STANDARDS_JSONS 参数化）"
    )
