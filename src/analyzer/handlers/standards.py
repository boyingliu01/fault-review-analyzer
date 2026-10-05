"""StandardsHandler — 复盘结论与研发规范库语义匹配的唯一实现。

Issue: #13 — Pipeline 拆分重构（Stage F）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.api.models import TaskInfo


class StandardsHandler:
    """把"分析结论"拼成查询文本，并整理匹配回来的规范条款。

    `AnalysisPipeline` 保留的是开关判断与 `PipelineResult.standard_matches` 的写回；
    matcher 本身的装配（embedding 生成器 + LLM provider + 规范库管理器）也留在
    pipeline —— 那些依赖的生命周期归 `close()`。

    查询文本由**结论**构成（标题 + 标签 + 根因 + 代码变更分析），而不是只由原始故障
    描述构成：规范匹配要回答的是"这条结论违反了哪份规范"，用未分析的原文去召回会漂。
    """

    def __init__(self, matcher_factory: Callable[[], Any]) -> None:
        self._matcher_factory = matcher_factory

    @staticmethod
    def build_query(
        task_data: TaskInfo,
        *,
        labels: list[dict[str, Any]] | None = None,
        root_causes: list[dict[str, Any]] | None = None,
        code_change_analysis: dict[str, Any] | None = None,
    ) -> str:
        """构造规范匹配查询文本（分析结论驱动）。"""
        parts: list[str] = [task_data.title or ""]

        for label in labels or []:
            parts.append(f"{label.get('name', '')} {label.get('description', '')}")

        for rc in root_causes or []:
            parts.append(f"{rc.get('cause_type', '')} {rc.get('description', '')}")

        if code_change_analysis:
            analysis_text = code_change_analysis.get("analysis_text", "")
            if analysis_text:
                parts.append(analysis_text[:1000])

        # 结论不足时补充故障描述，保证召回效果
        if sum(len(p) for p in parts) < 100 and task_data.description:
            parts.append(task_data.description[:1000])

        return "\n".join(p for p in parts if p).strip()

    async def match(
        self,
        task_data: TaskInfo,
        *,
        labels: list[dict[str, Any]] | None = None,
        root_causes: list[dict[str, Any]] | None = None,
        code_change_analysis: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        """召回 + 精排，返回 `(可写入 standard_matches 的条款列表, match_mode)`。

        `match_mode`（#64 现象 B）必须一起返回：空结果的四种成因（无候选 / 空查询 /
        关键词降级 / 精排后判定无关）在**条款列表这一面上外观完全相同**，只有模式能
        把它们分开。缺了它，报告就只能把"没能力判定"渲染成"没有相关规范"。
        """
        query_text = self.build_query(
            task_data,
            labels=labels,
            root_causes=root_causes,
            code_change_analysis=code_change_analysis,
        )
        if not query_text:
            return [], "empty"

        match_result = await self._matcher_factory().match(query_text)
        # 桩对象可能不带 match_mode；空串是**有意的未知态**，渲染面会把它显式打出来，
        # 不默认成 llm_rerank（那等于谎称"已精排"）。
        mode = str(getattr(match_result, "match_mode", "") or "")
        if not match_result.matches:
            return [], mode

        violated = [m.rule_id for m in match_result.violated]
        if violated:
            logger.info("规范匹配命中违规条款: {}", violated)
        return [m.to_dict() for m in match_result.matches], mode
