"""rank 5 parity 锁：pipeline 与批量脚本的复审证据材料必须同源。

历史缺陷（仓库自身测试实证 88 条/次误撤）：pipeline 结论域 fault_info 只取
新增行、且缺 image_evidence，而脚本侧 build_fault_info 取新增+删除行并带
image_evidence。ConclusionReviewer 的 INV-3 反证锚定面
``evidence_raw = 证据行 + diff 上下文窗口 + 截图 OCR``，锚定面偏小会把 refuted
降级为 insufficient_evidence（共识即撤销，宁缺毋滥），于是 pipeline 路径静默
误撤有效根因结论——属「修复未同步」型回归。

两路组装已上提到 src.analyzer.review.material 单一入口，本测试锁定：
1. 同一单据 pipeline 路径与脚本路径的 fault_info 与 evidence_raw 逐字一致；
2. 结论域 code_snippet 含删除行、违规域不含（两域语义边界）；
3. 截图 OCR 进入结论域锚定面；
4. 锚定在修复前代码（删除行）上的 refuted 不再被 INV-3 门槛误降级；
5. 初筛违规检测的 diff 证据与违规域 code_snippet 同源（#13 收口前各一份）。
"""

from datetime import datetime
from typing import Any

from scripts.rerun_conclusions import build_fault_info
from src.analyzer.review.conclusion_reviewer import ConclusionReviewer
from src.analyzer.review.material import (
    build_conclusion_fault_info,
    build_violation_fault_info,
)
from src.api.models import CommitInfo, DevelopmentInfo, TaskInfo
from src.config.models import ConclusionReviewConfig, LLMConfig

ADDED_LINE = "Page<Order> page = orderMapper.queryByPage(pageNo, pageSize);"
REMOVED_LINE = "List<Order> all = orderMapper.queryAll();"
IMAGE_OCR = "截图1: 监控显示 orderMapper.queryAll 单次返回 200 万行，堆内存 98%"

DIFF = (
    "diff --git a/src/Order.java b/src/Order.java\n"
    "index 111..222 100644\n"
    "--- a/src/Order.java\n"
    "+++ b/src/Order.java\n"
    "@@ -10,7 +10,7 @@\n"
    " context before\n"
    f"-{REMOVED_LINE}\n"
    f"+{ADDED_LINE}\n"
    " context after\n"
)

# 结论引用修复后代码（新增行）；修复前代码（删除行）只存在于 diff，须靠
# code_snippet 的删除行段进入上下文窗口，才能锚定以其为反证的 refuted。
CANDIDATE: dict[str, Any] = {
    "cause_type": "设计缺陷",
    "description": "订单查询未分页导致全量加载 OOM",
    "evidence": [ADDED_LINE],
}


def _task_dict() -> dict[str, Any]:
    """真实 TaskInfo → model_dump（pipeline 路径的输入形态）。"""
    task = TaskInfo(
        task_id=90000016,
        title="订单导出失败",
        description="导出任务超时，服务 OOM 重启",
        create_time=datetime(2026, 8, 1, 10, 0, 0),
        development=DevelopmentInfo(
            commits=[
                CommitInfo(
                    commit_id="c1",
                    message="分页改造",
                    time=datetime(2026, 8, 1, 9, 0, 0),
                    diff=DIFF,
                )
            ]
        ),
    )
    return task.model_dump(mode="json")


def _reviewer() -> ConclusionReviewer:
    return ConclusionReviewer(
        LLMConfig(api_key="k", model="m", base_url="https://gw.example"),
        ConclusionReviewConfig(enabled=True),
    )


def _evidence_raw(fault_info: dict[str, Any]) -> str:
    return _reviewer()._build_material(fault_info, dict(CANDIDATE))["evidence_raw"]


class TestCrossPathParity:
    """同一单据：pipeline 路径与脚本路径的材料必须逐字一致（rank 5 核心）。"""

    def test_fault_info_identical(self):
        task_dict = _task_dict()
        pipeline_info = build_conclusion_fault_info(task_dict, IMAGE_OCR)
        script_info = build_fault_info(task_dict, IMAGE_OCR)
        assert pipeline_info == script_info

    def test_evidence_raw_identical(self):
        """INV-3 锚定面 evidence_raw 两路一致——分叉即误撤的直接来源。"""
        task_dict = _task_dict()
        pipeline_raw = _evidence_raw(build_conclusion_fault_info(task_dict, IMAGE_OCR))
        script_raw = _evidence_raw(build_fault_info(task_dict, IMAGE_OCR))
        assert pipeline_raw == script_raw


class TestDomainSemantics:
    """两域 code_snippet 边界：违规域仅新增行，结论域含新增+删除行。"""

    def test_conclusion_snippet_includes_removed_lines(self):
        info = build_conclusion_fault_info(_task_dict(), IMAGE_OCR)
        assert ADDED_LINE in info["code_snippet"]
        assert REMOVED_LINE in info["code_snippet"]

    def test_violation_snippet_excludes_removed_lines(self):
        info = build_violation_fault_info(_task_dict())
        assert ADDED_LINE in info["code_snippet"]
        assert REMOVED_LINE not in info["code_snippet"]

    def test_violation_fault_info_has_no_image_evidence(self):
        """违规裁决只基于代码证据，不纳入截图 OCR。"""
        assert "image_evidence" not in build_violation_fault_info(_task_dict())

    def test_prescreen_evidence_is_same_source_as_violation_domain(self):
        """初筛喂给 ViolationDetector 的证据必须 == 违规域 code_snippet。

        #13 收口前 `AnalysisPipeline._collect_diff_content` 自带一份 `"\\n".join(
        extract_added_lines(...))`，rank-5 只收敛了复审侧。两份对"commit 无新增行"
        的处理不同（旧的留空元素 → 多一个空行），意味着初筛与复审看到的证据并不
        相同，而它们的输出（候选 vs 裁决）被下游当成同一件事。
        """
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler
        from src.analyzer.review.material import build_violation_diff_content

        task_dict = _task_dict()

        assert (
            build_violation_diff_content(task_dict)
            == build_violation_fault_info(task_dict)["code_snippet"]
        )
        assert CodeAnalysisHandler.collect_diff_content(TaskInfo(**task_dict)) == ADDED_LINE


class TestAnchoringSurface:
    """锚定面完整性：截图 OCR 与修复前代码都须进入 evidence_raw。"""

    def test_image_ocr_in_evidence_raw(self):
        """截图 OCR 进入结论域锚定面（此前 pipeline 路径缺失 → 误撤）。"""
        raw = _evidence_raw(build_conclusion_fault_info(_task_dict(), IMAGE_OCR))
        assert IMAGE_OCR in raw

    def test_refuted_anchored_on_removed_line_survives_gate(self):
        """锚定在修复前代码（删除行）的 refuted 不再被 INV-3 门槛误降级。

        删除行经 code_snippet 进入上下文窗口 → evidence_raw，故以删除行为
        key_evidence 的 refuted 通过反证门槛；旧 added-only 路径下锚定面不含
        删除行，同一 refuted 会被降级为 insufficient_evidence → 共识撤销 →
        误撤有效结论（77 条「缺修复前代码」撤销理由的机制根源）。
        """
        reviewer = _reviewer()
        material = reviewer._build_material(
            build_conclusion_fault_info(_task_dict(), IMAGE_OCR), dict(CANDIDATE)
        )
        assert reviewer.validate_verdict("refuted", REMOVED_LINE, material) == "refuted"
