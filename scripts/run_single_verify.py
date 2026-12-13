"""用第一个故障单跑完全流程，验证程序能否正常获取并分析数据。

用法: python scripts/run_single_verify.py <task_id>
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from loguru import logger

from src.analyzer import AnalysisPipeline, PipelineConfig, PipelineResult
from src.config.manager import ConfigManager


def _print_task_data(td: dict) -> None:
    """[任务数据] 段：基本信息、代码变更、复盘结论。"""
    print(f"\n[任务数据] task_id={td.get('task_id')}")
    print(f"  标题: {td.get('title', '')[:100]}")
    print(f"  描述: {td.get('description', '')[:100]}")
    print(f"  状态: {td.get('status')} | 优先级: {td.get('priority')}")
    dev = td.get("development")
    if dev and dev.get("commits"):
        print(f"  代码变更: {len(dev['commits'])} 个 commit")
        for c in dev["commits"][:3]:
            print(
                f"    - {c.get('commit_id', '')[:12]} | {c.get('message', '')[:60]}"
                f" | diff_len={len(c.get('diff', ''))}"
            )
    else:
        print("  代码变更: 无")
    fa = td.get("fault_analysis")
    print(f"  复盘结论: {list(fa.keys())}" if fa else "  复盘结论: 无")


def _print_labels(labels: list | None) -> None:
    """[标签] 段。"""
    if not labels:
        return
    print(f"\n[标签] {len(labels)} 个")
    for lb in labels[:5]:
        print(
            f"  - {lb.get('name')} (conf={lb.get('confidence', 0):.2f})"
            f" {lb.get('description', '')[:60]}"
        )


def _print_root_causes(root_causes: list | None) -> None:
    """[根因] 段。"""
    if not root_causes:
        return
    print(f"\n[根因] {len(root_causes)} 个")
    for rc in root_causes[:5]:
        print(f"  - [{rc.get('cause_type')}] {rc.get('description', '')[:80]}")


def _print_violations(violations: list | None) -> None:
    """[违规] 段。"""
    if not violations:
        return
    print(f"\n[违规] {len(violations)} 个")
    for v in violations[:5]:
        print(f"  - [{v.get('rule_id')}] {v.get('rule_name', '')[:50]} ({v.get('severity')})")


def _print_code_change(cca: dict) -> None:
    """[代码变更分析] 段。"""
    print(f"\n[代码变更分析] summary: {str(cca.get('summary', ''))[:100]}")
    print(f"  检测模式: {cca.get('detected_patterns', [])}")


def _print_improvements(improvements: list | None) -> None:
    """[改进建议] 段。"""
    if not improvements:
        return
    print(f"\n[改进建议] {len(improvements)} 条")
    for imp in improvements[:5]:
        print(
            f"  - [{imp.get('priority')}] {imp.get('root_cause', '')[:50]}"
            f": {imp.get('measure', '')[:50]}"
        )


def _print_report(report: str) -> None:
    """[报告] 段：长度 + 前 20 行预览。"""
    print(f"\n[报告] 长度 {len(report)} 字符")
    print("  报告预览:")
    for line in report.split("\n")[:20]:
        print(f"    {line}")


def _print_header(task_id: int, result: PipelineResult) -> None:
    """表头：分隔线 + 任务/耗时/error + 分隔线。"""
    print("\n" + "=" * 70)
    print(
        f"任务: {task_id} | 处理耗时: {result.processing_time:.2f}s"
        f" | error: {result.error or '无'}"
    )
    print("=" * 70)


def _print_body(result: PipelineResult) -> None:
    """各数据段；每段"有才打"，段内顺序固定（脚本的输出契约）。"""
    if result.task_data:
        _print_task_data(result.task_data)
    _print_labels(result.labels)
    _print_root_causes(result.root_causes)
    _print_violations(result.violations)
    if result.code_change_analysis:
        _print_code_change(result.code_change_analysis)
    _print_improvements(result.improvements)
    if result.report:
        _print_report(result.report)


def _pipeline_config() -> PipelineConfig:
    """验证用配置：开 LLM 但不开深度根因，避免额外 API 调用。"""
    return PipelineConfig(
        use_cache=True,
        use_llm=True,  # 启用 LLM 分析（标签 + 根因）
        generate_labels=True,
        analyze_root_cause=True,
        analyze_root_cause_deep=False,  # 深度根因先不开，避免额外 API 调用
        check_rules=True,
        match_standards=True,
        generate_report=True,
    )


async def run_single(task_id: int) -> None:
    """跑单个任务全流程并打印结果。"""
    config_manager = ConfigManager()
    config = config_manager.load()

    pipeline = AnalysisPipeline(config_manager, _pipeline_config())
    async with pipeline:
        result = await pipeline.run_single(task_id)

    # 表头一定要打（含 error 字样）；**出错时到此为止**，不打印任何数据段。
    _print_header(task_id, result)
    if result.error:
        logger.error(f"分析失败: {result.error}")
        return
    _print_body(result)


if __name__ == "__main__":
    task_id = int(sys.argv[1])
    asyncio.run(run_single(task_id))
