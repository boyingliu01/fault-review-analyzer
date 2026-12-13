"""根因分析服务"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from typing import Any

from loguru import logger

from src.analysis.root_cause.improvement_validator import ImprovementValidator
from src.analysis.root_cause.models import (
    ActionableImprovement,
    ExistingFaultAnalysis,
    FaultAnalysisInput,
    RootCause,
    RootCauseAnalysisResult,
)
from src.analysis.root_cause.prompts import ROOT_CAUSE_ANALYSIS_PROMPT, render_incident_context


def _camel_to_snake(name: str) -> str:
    """Convert camelCase to snake_case."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _convert_value(value: Any) -> Any:
    """递归转换单个值：dict → 改键名；list → 逐项处理；其余原样。"""
    if isinstance(value, dict):
        return _convert_keys(value)
    if isinstance(value, list):
        return [_convert_keys(item) if isinstance(item, dict) else item for item in value]
    return value


def _convert_keys(data: Any) -> Any:
    """Recursively convert camelCase keys to snake_case."""
    if not isinstance(data, dict):
        return data
    return {_camel_to_snake(key): _convert_value(value) for key, value in data.items()}


def _review_improvements(result_data: dict[str, Any]) -> dict[str, Any]:
    """对 LLM 产出的改进措施做"可落地性"判定（ROADMAP §1）。

    判据见 `improvement_validator`：只判能确定性判定的部分，拿不准的记 `unsure`
    ——**不判不通过**，避免误杀合理建议。本函数只把结果落进返回对象，
    让下游（报告 / 人工复核）能看见"哪几条是空话"。
    """
    validator = ImprovementValidator()
    improvements = result_data.get("actionable_improvements") or []
    actions = [str(item.get("action") or "") for item in improvements if isinstance(item, dict)]
    return validator.summarize(validator.validate(actions))


class RootCauseAnalyzer:
    """根因分析器"""

    def __init__(self, llm_client: Any) -> None:
        """
        初始化根因分析器

        Args:
            llm_client: LLM客户端，需提供 generate(prompt) -> str 方法
        """
        self.llm_client = llm_client

    @staticmethod
    def _evidence_text(evidence: Any) -> str:
        """证据渲染：列表用「；」拼接，其余转字符串。"""
        if isinstance(evidence, list):
            return "；".join(str(e) for e in evidence)
        return str(evidence)

    def _render_prior_root_causes(self, prior: list[dict[str, Any]]) -> str:
        """把普通根因链路结论渲染为 prompt 文本（深度分析的事实锚点）。"""
        if not prior:
            return (
                "（无。本单未经普通根因分析或无代码变更——"
                "此时更要严守证据边界，证据不足的层面如实降级）"
            )
        lines: list[str] = []
        for idx, rc in enumerate(prior, 1):
            evidence_text = self._evidence_text(rc.get("evidence") or [])
            lines.append(
                f"{idx}. [{rc.get('cause_type', '')}] {rc.get('description', '')}"
                f"\n   证据: {evidence_text}"
            )
        return "\n".join(lines)

    def _render_introduce_task_diff(self, diff: str) -> str:
        """渲染引入单代码变更区块内容（无引入单号时输出占位说明）。"""
        diff = (diff or "").strip()
        if not diff:
            return (
                "（无。故障单未填写引入单号，或引入单无代码变更——"
                "此时以故障单自身 diff 的旧代码与描述证据为准）"
            )
        return diff

    @staticmethod
    def _render_requirement_lines(ctx: Any) -> list[str]:
        """需求单据区块：单号 + 标题，描述有则原文、无则显式声明为空。"""
        if not ctx.requirement_no:
            return []
        label = {"parent_task": "父需求/任务单", "introduce_task": "引入任务单"}.get(
            ctx.source, "关联单据"
        )
        lines = [f"- {label}: {ctx.requirement_no} {ctx.requirement_title}"]
        if ctx.requirement_desc:
            lines.append(f"- 需求描述原文:\n{ctx.requirement_desc}")
        else:
            lines.append("- 需求描述: （空——该单据未填写需求内容）")
        return lines

    @staticmethod
    def _render_test_case_line(test_case_ids: list[Any]) -> str:
        """测试用例 ID 行（最多列 20 个，超出时注明总数）。"""
        if not test_case_ids:
            return "- 故障单关联测试用例: （无关联记录）"
        ids_text = ", ".join(str(i) for i in test_case_ids[:20])
        more = f"（共 {len(test_case_ids)} 个，仅列前 20）" if len(test_case_ids) > 20 else ""
        return f"- 故障单关联测试用例 ID: {ids_text} {more}".rstrip()

    @staticmethod
    def _render_data_gaps(data_gaps: list[str]) -> list[str]:
        """证据缺失声明：分析时必须如实引用，不得脑补缺失部分。"""
        if not data_gaps:
            return []
        return ["- 证据缺失声明（分析时必须如实引用，不得脑补缺失部分）:"] + [
            f"  * {gap}" for gap in data_gaps
        ]

    @staticmethod
    def _render_requirement_context(ctx: Any) -> str:
        """渲染需求-测试传导链证据区块（无证据时输出 gap 声明）。"""
        lines = RootCauseAnalyzer._render_requirement_lines(ctx)
        lines.append(RootCauseAnalyzer._render_test_case_line(ctx.test_case_ids))
        lines.extend(RootCauseAnalyzer._render_data_gaps(ctx.data_gaps))
        return "\n".join(lines)

    def _render_incident_block(self, incident_context: dict[str, Any] | None) -> str:
        """渲染深度模板 {incident_block} 变量值（m4/m14：标题与空行控制都在变量值内）。

        context 为 None 时返回空串——占位行渲染后与改前模板字节级一致（AC-5.1）。
        """
        body = render_incident_context(incident_context)
        if not body:
            return ""
        return f"\n## 关联 Incident 信息\n\n{body}\n"

    def _build_prompt(
        self, fault_input: FaultAnalysisInput, existing_analysis: ExistingFaultAnalysis
    ) -> str:
        """构建Prompt"""
        return ROOT_CAUSE_ANALYSIS_PROMPT.format(
            task_no=fault_input.task_no,
            title=fault_input.title,
            description=fault_input.description,
            task_src=fault_input.task_src,
            created_date=fault_input.created_date,
            finish_date=fault_input.finish_date,
            prior_root_causes=self._render_prior_root_causes(fault_input.prior_root_causes),
            introduce_task_diff=self._render_introduce_task_diff(fault_input.introduce_task_diff),
            requirement_context=self._render_requirement_context(fault_input.requirement_context),
            incident_block=self._render_incident_block(fault_input.incident_context),
            dev_catalog=existing_analysis.dev_catalog,
            dev_catalog_detail=existing_analysis.dev_catalog_detail,
            dev_reason=existing_analysis.dev_reason,
            dev_conclusion=existing_analysis.dev_conclusion,
            dev_improve_stage=existing_analysis.dev_improve_stage,
            test_catalog=existing_analysis.test_catalog,
            test_catalog_detail=existing_analysis.test_catalog_detail,
            test_reason=existing_analysis.test_reason,
            test_conclusion=existing_analysis.test_conclusion,
            test_improve_stage=existing_analysis.test_improve_stage,
        )

    @staticmethod
    def _strip_fence(text: str) -> str:
        """有 markdown 围栏时截取首个 `{` 到末个 `}` 之间；否则原样返回。"""
        if "```" not in text:
            return text
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return text[start : end + 1]
        return text

    @staticmethod
    def _parse_json_loose(response: str) -> dict[str, Any] | None:
        """宽松解析 LLM 的 JSON 响应（容忍 markdown 围栏/前后杂文）。

        代理模型偶发把 JSON 包在 ```json 围栏里或附加说明文字，
        直接 json.loads 会失败导致整单深度分析丢失。
        """
        t = (response or "").strip()
        if not t:
            return None
        try:
            data = json.loads(RootCauseAnalyzer._strip_fence(t))
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    async def _generate_parsed(self, prompt: str, task_no: str) -> dict[str, Any]:
        """调用 LLM 并解析为 dict；两次都无法解析才抛 ValueError。"""
        parsed: dict[str, Any] | None = None
        response = ""
        for attempt in range(2):
            response = await self.llm_client.generate(prompt)
            logger.debug("LLM响应长度: {}", len(response))
            parsed = self._parse_json_loose(response)
            if parsed is not None:
                break
            logger.warning(
                "根因分析响应无法解析为JSON(task_no={}，第{}次)，重试",
                task_no,
                attempt + 1,
            )
        if parsed is None:
            raise ValueError(f"根因分析响应无法解析为JSON: {response[:200]}")
        return parsed

    @staticmethod
    def _to_result(result_data: dict[str, Any]) -> RootCauseAnalysisResult:
        """snake_case 字典 → RootCauseAnalysisResult。"""
        requirement_check = result_data.get("requirement_check")
        return RootCauseAnalysisResult(
            problem_category=result_data.get("problem_category", ""),
            initial_cause=result_data.get("initial_cause", ""),
            deep_root_causes=[RootCause(**r) for r in result_data.get("deep_root_causes", [])],
            actionable_improvements=[
                ActionableImprovement(**r) for r in result_data.get("actionable_improvements", [])
            ],
            checklist_recommendations=result_data.get("checklist_recommendations", []),
            requirement_check=requirement_check if isinstance(requirement_check, dict) else {},
            improvement_review=_review_improvements(result_data),
        )

    async def analyze(
        self, fault_input: FaultAnalysisInput, existing_analysis: ExistingFaultAnalysis
    ) -> RootCauseAnalysisResult:
        """
        执行根因分析

        Args:
            fault_input: 故障分析输入
            existing_analysis: 现有故障复盘结论

        Returns:
            RootCauseAnalysisResult: 根因分析结果
        """
        prompt = self._build_prompt(fault_input, existing_analysis)
        logger.debug("开始调用LLM进行根因分析，task_no={}", fault_input.task_no)

        parsed = await self._generate_parsed(prompt, fault_input.task_no)

        # 转换camelCase键为snake_case。⚠️ 原实现调用两次 _convert_keys，第一次的结果
        # 又喂给第二次；第二次基本是恒等变换，但保留双调用以免改变任何边界行为。
        result_data = _convert_keys(_convert_keys(parsed))

        return self._to_result(result_data)

    def analyze_to_dict(
        self, fault_input: FaultAnalysisInput, existing_analysis: ExistingFaultAnalysis
    ) -> dict:
        """
        同步版本：将分析结果转为字典

        Returns:
            dict: 根因分析结果的字典形式
        """
        import asyncio

        result = asyncio.run(self.analyze(fault_input, existing_analysis))
        return asdict(result)
