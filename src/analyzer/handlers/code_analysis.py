"""CodeAnalysisHandler — responsible for code change analysis and violation pre-screen.

Issue: #13 — Pipeline 拆分重构（Stage C）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.review.material import build_violation_diff_content

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.api.models import CommitInfo, TaskInfo


def to_analysis_commits(commits: list[CommitInfo]) -> list[dict[str, Any]]:
    """`CommitInfo` → `CodeChangeAnalyzer` 期望的 dict 形态（全仓唯一一份）。

    这段 8 键映射曾同时写在 `pipeline._analyze_code_changes` 与聚类侧各一份
    （逐字重复），字段改名（``changes`` → ``files_changed``）与时间序列化都在两处
    各做一遍；聚类的"代码变更增强文本"与代码分析本就该看同一份提交视图。
    """
    return [
        {
            "commit_id": commit.commit_id,
            "author": commit.author,
            "message": commit.message,
            "diff": commit.diff,
            "files_changed": commit.changes,
            "branch": commit.branch,
            "repository": commit.repository,
            "timestamp": commit.time.isoformat() if commit.time else "",
        }
        for commit in commits
    ]


class CodeAnalysisHandler:
    """代码变更分析与规范违规初筛的**唯一实现**。

    `AnalysisPipeline` 保留的部分是"要不要做"的判断（`use_llm` 开关、有无 diff）
    与结果落到 `PipelineResult` 的合并语义；本类负责"具体怎么算"。

    依赖用工厂注入且写成 `lambda: self._get_xxx()`：`patch.object(pipeline,
    "_get_code_change_analyzer")` 换的是实例属性，捕获绑定方法会把 patch 之前的
    实现冻在建 handler 那一刻。LLM provider 的创建权留在 pipeline（要登记进
    `_llm_providers` 由 `close()` 收尾）。
    """

    def __init__(
        self,
        code_change_analyzer_factory: Callable[[], Any] | None = None,
        violation_detector_factory: Callable[[], Any] | None = None,
        llm_provider_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._code_change_analyzer_factory = code_change_analyzer_factory
        self._violation_detector_factory = violation_detector_factory
        self._llm_provider_factory = llm_provider_factory
        self._llm_provider: Any | None = None

    def _resolve_llm_provider(self) -> Any | None:
        """返回 LLM provider（注入优先，其次工厂懒建并记忆）；未配置时返回 None。"""
        if self._llm_provider is None and self._llm_provider_factory is not None:
            self._llm_provider = self._llm_provider_factory()
        return self._llm_provider

    @staticmethod
    def has_code_changes(task_data: TaskInfo) -> bool:
        """业务规则 1：只有真有代码变更的故障单才进分析与违规初筛。

        `is_commit_code` 未填充（默认 'N'）时降级看 `development.commits`，保证向后
        兼容；等价于旧实现的两道判断（先看标记/提交，再要求 development 存在）。
        """
        development = task_data.development
        if development is None:
            return False
        return task_data.is_commit_code == "Y" or bool(development.commits)

    @staticmethod
    def build_commits_data(task_data: TaskInfo) -> list[dict[str, Any]]:
        """把故障单的提交列表转成分析器视图（无 development 时为空列表）。"""
        development = task_data.development
        return [] if development is None else to_analysis_commits(development.commits)

    @staticmethod
    def collect_diff_content(task_data: TaskInfo) -> str:
        """全部 commit 的新增行内容（与初筛违规检测、复审违规域同一实现）。"""
        return build_violation_diff_content(task_data.model_dump(mode="json"))

    def build_analysis(
        self, commits_data: list[dict[str, Any]], llm_analysis: str
    ) -> dict[str, Any]:
        """组装 `result.code_change_analysis`（diff 统计 + 模式检测 + 文本 + LLM 结论）。

        `analysis_text` 是人读摘要、`llm_analysis` 同时单列一份：报告侧两者都要用，
        把 LLM 文本只并进摘要会让机器可读输出丢掉它。
        """
        analyzer = (
            self._code_change_analyzer_factory() if self._code_change_analyzer_factory else None
        )
        if analyzer is None:
            msg = "CodeAnalysisHandler 缺少 CodeChangeAnalyzer 依赖装配"
            raise RuntimeError(msg)

        analysis_result = analyzer.analyze_code_changes(commits_data)
        analysis_text = analyzer.generate_analysis_text(commits_data)
        if llm_analysis:
            analysis_text = f"{analysis_text}; LLM分析: {llm_analysis}"

        return {
            "summary": analysis_result["summary"],
            "diff_stats": analysis_result["diff_stats"],
            "detected_patterns": analysis_result["detected_patterns"],
            "analysis_text": analysis_text,
            "llm_analysis": llm_analysis,
        }

    def detect_violations(self, diff_content: str, task_data: TaskInfo) -> list[dict]:
        """用 ViolationDetector 做规范违规初筛（候选，后续由 Delphi 复审裁决）。

        Args:
            diff_content: 新增行拼成的证据文本
            task_data: 任务信息

        Returns:
            违规列表，每项包含rule_id/rule_name/severity/message/evidence
        """
        detector = self._violation_detector_factory() if self._violation_detector_factory else None
        if detector is None:
            msg = "CodeAnalysisHandler 缺少 ViolationDetector 依赖装配"
            raise RuntimeError(msg)

        fault_info = {
            "task_id": task_data.task_id if hasattr(task_data, "task_id") else 0,
            "title": task_data.title if hasattr(task_data, "title") else "",
            "description": task_data.description if hasattr(task_data, "description") else "",
            "code_snippet": diff_content,
        }

        detection = detector.detect(fault_info)
        if not detection.is_violation:
            return []

        # 将ViolationDetection转换为统一的violation字典格式。
        # 优先用 rule_details（逐规则对齐）：旧实现所有规则共用
        # violation_types[0] 作为 message，多规则命中时 message 与
        # rule_id 错位（如 SEC-J00033 显示"非线程安全集合"）。
        violations = []
        if detection.rule_details:
            for detail in detection.rule_details:
                violations.append(
                    {
                        "rule_id": detail.get("rule_id", ""),
                        # 展示用可读名称（中文描述），对齐 RulesEngine 路径
                        "rule_name": detail.get("description", ""),
                        "severity": "warning",
                        "message": detail.get("description", ""),
                        "evidence": detail.get("evidence", []),
                    }
                )
            return violations

        for rule_label in detection.violated_rules:
            # rule_label 格式: "J000066:empty_catch" 或 "empty_catch"
            parts = rule_label.split(":", 1) if ":" in rule_label else ["", rule_label]
            rule_id = parts[0] if len(parts) > 1 else ""
            rule_name = parts[1] if len(parts) > 1 else parts[0]

            violations.append(
                {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "severity": "warning",
                    "message": detection.violation_type or "",
                    "evidence": [detection.evidence] if detection.evidence else [],
                }
            )

        return violations

    async def llm_analyze_code_diff(self, commits: list[dict[str, Any]]) -> str:
        """异步调用LLM分析代码变更diff。

        独立成方法（而非塞进 `CodeChangeAnalyzer.generate_analysis_text`）的原因是
        那边是同步方法，无法 await 异步 LLM 调用。

        Args:
            commits: commit信息列表（含diff）

        Returns:
            LLM分析结果摘要（最多500字符）
        """
        provider = self._resolve_llm_provider()
        if provider is None:
            return ""

        # 构建diff内容
        diffs_summary = []
        for c in commits:
            diff = c.get("diff", "")
            if diff:
                diff_preview = diff[:3000]
                diffs_summary.append(
                    f"Commit: {c.get('message', '')}\n"
                    f"Files: {', '.join(c.get('files_changed', []))}\n"
                    f"Diff preview:\n{diff_preview}"
                )

        if not diffs_summary:
            return ""

        combined = "\n---\n".join(diffs_summary[:5])

        system_prompt = (
            "你是一个资深代码审查专家。请**仅基于代码变更（diff）本身**进行分析。\n"
            "重要原则：\n"
            "- 代码变更是唯一可信的证据，不要根据故障描述做推测\n"
            "- 区分'删除代码'和'将代码移入条件分支'是完全不同的操作\n"
            "- 如果diff中删除的行和新增的行内容相似，通常是代码移动/重组，而非删除\n"
            "- 只描述代码实际做了什么，不要臆测业务背景\n"
            "请用简短的中文回答。"
        )
        user_prompt = (
            "请分析以下代码变更，仅基于diff内容：\n"
            "1. 代码实际做了什么改动（区分新增/删除/移动）\n"
            "2. 修改前后的行为差异\n"
            "3. 这个改动的核心目的\n"
            "4. 潜在风险（包括可能的副作用）\n\n"
            f"代码变更：\n{combined}\n\n"
            "请用3-5句话总结。"
        )

        try:
            result = await provider.generate(system=system_prompt, user=user_prompt)
            return str(result)[:500]
        except Exception as e:  # noqa: BLE001 LLM 摘要只是加速人工阅读，失败返回空串由规则引擎结论兜底
            logger.warning(f"LLM代码分析失败: {e}")
            return ""
