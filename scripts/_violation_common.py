"""违规重算脚本共用：规则引擎 + ViolationDetector 的输入构造与输出整形。"""

from __future__ import annotations

from typing import Any

from src.rules.engine import RulesEngine
from src.utils.diff_utils import extract_added_lines


def rule_violations(task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """RulesEngine 命中（pipeline 违规域的第一段）。"""
    return [
        {
            "rule_id": v.rule_id,
            "rule_name": v.rule_name,
            "severity": v.severity,
            "message": v.message,
            "evidence": v.evidence,
        }
        for v in RulesEngine().check(task_data)
    ]


def diff_content(task_data: dict[str, Any]) -> str:
    """各 commit 新增行拼接（与 pipeline 违规域同源）。"""
    dev = task_data.get("development") or {}
    return "\n".join(
        extract_added_lines(c.get("diff", "")) for c in dev.get("commits", []) if c.get("diff")
    )


def detector_input(task_data: dict[str, Any], code: str) -> dict[str, Any]:
    """ViolationDetector 的入参（与 pipeline 同源）。"""
    return {
        "task_id": task_data.get("task_id", 0),
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "code_snippet": code,
    }


def by_rule_details(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """逐规则对齐输出（与 pipeline._detect_violations 一致）。"""
    return [
        {
            "rule_id": detail.get("rule_id", ""),
            # rule_name 语义统一（rank 5）：取 description（展示用可读名）
            "rule_name": detail.get("description", ""),
            "severity": "warning",
            "message": detail.get("description", ""),
            "evidence": detail.get("evidence", []),
        }
        for detail in details
    ]
