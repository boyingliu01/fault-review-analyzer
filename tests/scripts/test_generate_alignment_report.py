"""generate_alignment_report.py 的行为锁（#68）。

回归背景：sprint-20261009-01（#67）CLOSE 时报告 FAIL score=0.0 reqs=0——
extract_reqs 只认 `### REQ-*` markdown 标题（真实 spec 是结构化 YAML
requirements[].id），extract_test_reqs 只扫写死的 tests/ui（该 sprint 测试
在 tests/cache、tests/analyzer、tests/report）。本文件钉住修复后的两条主径
+ 兜底 + 可配置扫描范围。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from scripts.generate_alignment_report import build_report, extract_reqs

if TYPE_CHECKING:
    from pathlib import Path

# 当前 sprint 模板的真实形态：结构化 YAML requirements[].id（.sprint-state/specification.yaml）
STRUCTURED_SPEC = """\
goal: >-
  非 UI sprint 的示例规格：测试散布在 tests/cache 与 tests/analyzer。

requirements:
  - id: REQ-1
    title: 存取
    detail: analysis 表读写
  - id: REQ-2
    title: 写侧
    detail: pipeline 落库

acceptance_criteria:
  - id: AC1
    scenario: roundtrip
    expected: 存取一致
"""

# 旧格式：markdown 标题承载 REQ（兜底路径不得破坏）
MARKDOWN_SPEC = """\
# 规格说明书

### REQ-101 缓存读取
### REQ-102 写侧落库

requirements 段缺失，走标题兜底。
"""


def _write_test(root: Path, rel: str, req: str) -> None:
    fp = root / rel
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(
        f"# @test {req} 覆盖说明\ndef test_something():\n    assert True\n",
        encoding="utf-8",
    )


def _run(tmp_path: Path, spec: str, extra: str = "") -> dict:
    root = tmp_path / "repo"
    spec_path = root / ".sprint-state" / "specification.yaml"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(spec + extra, encoding="utf-8")
    out = root / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"
    report = build_report(spec_path=spec_path, root=root, out_path=out)
    assert out.exists()  # 报告必须落盘（Phase 4 证据的物理形态）
    return report


class TestStructuredYamlSpec:
    """主径：结构化 YAML requirements[].id + 非 UI 目录扫描（#68 的病灶场景）。"""

    def test_non_ui_sprint_full_coverage_passes(self, tmp_path):
        root = tmp_path / "repo"
        # 测试故意分散在非 UI 目录——修复前只扫 tests/ui 必然 reqs 全 missing
        _write_test(root, "tests/cache/test_analysis_store.py", "REQ-1")
        _write_test(root, "tests/analyzer/test_analysis_payload.py", "REQ-2")

        report = _run(tmp_path, STRUCTURED_SPEC)

        assert report["alignment_status"] == "PASS"
        assert report["score"] == 100.0
        assert report["misaligned_tests"] == []
        assert report["scan_scope"] == "default"
        assert report["scan_paths"] == ["tests"]
        assert report["scanned_test_files"] == 2

    def test_missing_req_reported_not_score_zero(self, tmp_path):
        root = tmp_path / "repo"
        _write_test(root, "tests/cache/test_a.py", "REQ-1")  # REQ-2 无 @test 注解

        report = _run(tmp_path, STRUCTURED_SPEC)

        assert report["alignment_status"] == "FAIL"
        assert report["score"] == 50.0
        assert [m["spec_requirement"] for m in report["misaligned_tests"]] == ["REQ-2"]

    def test_reqs_without_req_prefix_ignored(self, tmp_path):
        # requirements[].id 存在但都不是 REQ-* 形态（如 AC 混入）→ 按空需求集处理
        spec = STRUCTURED_SPEC.replace("id: REQ-1", "id: AC-X").replace("id: REQ-2", "id: AC-Y")
        report = _run(tmp_path, spec)
        assert report["alignment_status"] == "FAIL"  # 空需求集不静默放行
        assert report["score"] == 0.0


class TestMarkdownFallback:
    """兜底：旧格式 `### REQ-*` 标题仍可抽取。"""

    def test_markdown_headings_extracted(self, tmp_path):
        assert extract_reqs(MARKDOWN_SPEC) == ["REQ-101", "REQ-102"]

    def test_markdown_spec_end_to_end(self, tmp_path):
        root = tmp_path / "repo"
        _write_test(root, "tests/ui/test_x.py", "REQ-101")
        _write_test(root, "tests/report/test_y.py", "REQ-102")

        report = _run(tmp_path, MARKDOWN_SPEC)

        assert report["alignment_status"] == "PASS"
        assert report["score"] == 100.0

    def test_structured_takes_priority_over_markdown(self, tmp_path):
        spec = STRUCTURED_SPEC + "\n### REQ-STALE 不应被双计\n"
        reqs = extract_reqs(spec)
        assert reqs == ["REQ-1", "REQ-2"]


class TestScanDirsConfig:
    """test_scan_dirs 可配置（spec 声明，相对仓库根，显式意图最高优先）。"""

    def test_spec_declared_scan_dirs_respected(self, tmp_path):
        root = tmp_path / "repo"
        _write_test(root, "pkg-tests/test_a.py", "REQ-1")
        _write_test(root, "tests/elsewhere/test_b.py", "REQ-2")

        report = _run(tmp_path, STRUCTURED_SPEC, extra="\ntest_scan_dirs:\n  - pkg-tests\n")

        assert report["scan_scope"] == "test_scan_dirs"
        assert report["scan_paths"] == ["pkg-tests"]
        assert report["scanned_test_files"] == 1  # tests/elsewhere 不在扫描范围
        assert report["alignment_status"] == "FAIL"  # REQ-2 因此不可见

    def test_invalid_scan_dirs_falls_back_to_tests(self, tmp_path):
        report = _run(tmp_path, STRUCTURED_SPEC, extra="\ntest_scan_dirs: not-a-list\n")
        assert report["scan_scope"] == "default"
        assert report["scan_paths"] == ["tests"]


class TestTestPlanScopedScan:
    """test_plan 声明的真实文件路径限定扫描范围（防跨 sprint REQ-ID 撞车假 PASS）。

    实测背景：#67 spec 的 REQ-1..4 与旧 UI sprint 留在 tests/ui 的注解同名，
    全仓扫描会把旧注解当覆盖证据 → 假 PASS。
    """

    # 真实 spec 的 test_plan 形态：单键 dict 列表（路径键 + 自由文本键混排）
    SPEC_WITH_TEST_PLAN = (
        STRUCTURED_SPEC
        + """\

test_plan:
  - tests/cache/test_analysis_store.py: >-
      roundtrip / 惰性过期
  - tests/analyzer/test_pipeline_x.py: >-
      写侧行为锁
  - pipeline 写侧: >-
      run_single 后落库被调（自由文本，不是路径，应被忽略）
"""
    )

    def test_plan_paths_scope_excludes_stale_annotations(self, tmp_path):
        root = tmp_path / "repo"
        # 撞车源：别的 sprint 留下的同名 REQ 注解
        _write_test(root, "tests/ui/test_review_data.py", "REQ-1")
        _write_test(root, "tests/ui/test_review_data.py", "REQ-2")
        # 本 sprint 声明的测试工件：REQ-1 已注解；test_pipeline_x.py 存在但
        # REQ-2 无注解（scan_paths 只计声明且存在的文件）
        _write_test(root, "tests/cache/test_analysis_store.py", "REQ-1")
        (root / "tests" / "analyzer").mkdir(parents=True)
        (root / "tests" / "analyzer" / "test_pipeline_x.py").write_text(
            "def test_persist():\n    assert True\n", encoding="utf-8"
        )

        report = _run(tmp_path, self.SPEC_WITH_TEST_PLAN)

        assert report["scan_scope"] == "test_plan"
        assert len(report["scan_paths"]) == 2  # 两个 .py 路径键；自由文本键被忽略
        assert report["alignment_status"] == "FAIL"  # 旧注解不再顶包
        assert [m["spec_requirement"] for m in report["misaligned_tests"]] == ["REQ-2"]

    def test_plan_paths_annotated_passes(self, tmp_path):
        root = tmp_path / "repo"
        _write_test(root, "tests/cache/test_analysis_store.py", "REQ-1")
        _write_test(root, "tests/analyzer/test_pipeline_x.py", "REQ-2")
        # 本 sprint 声明的工件之外还有一个带注解的文件——不进扫描范围
        _write_test(root, "tests/ui/test_stale.py", "REQ-1")

        report = _run(tmp_path, self.SPEC_WITH_TEST_PLAN)

        assert report["scan_scope"] == "test_plan"
        assert report["scanned_test_files"] == 2
        assert report["alignment_status"] == "PASS"

    def test_plan_without_resolvable_paths_falls_back(self, tmp_path):
        # test_plan 全是自由文本键 → 无可解析路径 → 兜底全 tests/ 扫描
        spec = STRUCTURED_SPEC + "\ntest_plan:\n  - pipeline 写侧: 描述\n"
        root = tmp_path / "repo"
        _write_test(root, "tests/analyzer/test_x.py", "REQ-1")
        _write_test(root, "tests/cache/test_y.py", "REQ-2")

        report = _run(tmp_path, spec)

        assert report["scan_scope"] == "default"
        assert report["alignment_status"] == "PASS"

    def test_report_json_is_wellformed(self, tmp_path):
        out = tmp_path / "repo" / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"
        _run(tmp_path, STRUCTURED_SPEC)
        raw = json.loads(out.read_text(encoding="utf-8"))
        # check_alignment_evidence.py 依赖的字段一个不能少
        for key in ("alignment_status", "score", "head_commit", "spec_hash", "misaligned_tests"):
            assert key in raw
