"""复审证据材料组装的单一入口（rank 5：消除 fault_info 三路分叉）。

历史缺陷（仓库自身测试实证 88 条/次误撤）：fault_info 组装曾在 pipeline 与
多个批量脚本中各写一份，出现分叉——pipeline 结论域只取新增行、且缺
image_evidence，而脚本侧 build_fault_info 取新增+删除行并带 image_evidence。
由于 ConclusionReviewer 的 INV-3 反证门槛锚定面
``evidence_raw = 证据行 + diff 上下文窗口 + 截图 OCR 原文``，锚定面越小，越多
refuted 被降级为 insufficient_evidence，而后者共识即撤销（宁缺毋滥），于是
pipeline 路径静默误撤有效根因结论——属「修复未同步」型回归。

本模块把 fault_info 组装收敛为唯一实现，pipeline 与全部批量脚本统一调用，
从结构上杜绝再次分叉。两域材料语义差异在此显式固化：

- 违规域（build_violation_fault_info）：code_snippet 仅新增行，与初筛
  ViolationDetector 的命中面一致（删除行/上下文行是历史或被移除代码，混入
  会把它们误判为本次引入）；不纳入 image_evidence（违规裁决只基于代码证据）。
- 结论域（build_conclusion_fault_info）：code_snippet 含新增+删除行（引入单号
  非必填、修复前代码的缺失属常态，删除行让故障单自身携带的前置状态进材料），
  并透传 image_evidence（故障单截图 OCR，属故障单自身信息的辅助证据）。

字段契约（review/base.py 的 _build_material 与 _item_identity 依赖）：
- ``task_id`` / ``title`` / ``description``：故障背景（description 在此统一
  截断到 _DESC_LIMIT 约束字典体积；材料层还会再截断到 200 字）。
- ``code_snippet``：diff 证据文本（违规域=新增行；结论域=新增+删除行）。
- ``image_evidence``：故障单截图 OCR（仅结论域；缺失属常态，返回空串）。
"""

from __future__ import annotations

from typing import Any

from src.utils.diff_utils import extract_added_lines, extract_removed_lines

__all__ = [
    "build_conclusion_fault_info",
    "build_violation_diff_content",
    "build_violation_fault_info",
]

# description 进入 fault_info 的统一截断长度。材料层（_build_material）还会
# 再截断到 200 字，此处仅约束字典体积，避免超长描述在多处重复承载。
_DESC_LIMIT = 500


def _commits_of(task_data: Any) -> list[Any]:
    """取 development.commits 列表；任一层结构不符都返回空列表（不抛异常）。"""
    if not isinstance(task_data, dict):
        return []
    development = task_data.get("development")
    if not isinstance(development, dict):
        return []
    commits = development.get("commits")
    return commits if isinstance(commits, list) else []


def _diff_of(commit: Any) -> str:
    """单个 commit 的 diff 文本；非 dict 或空 diff 返回空串。"""
    if not isinstance(commit, dict):
        return ""
    diff = commit.get("diff")
    return str(diff) if diff else ""


def _iter_commit_diffs(task_data: Any) -> list[str]:
    """按序取出全部 commit 的非空 diff 文本。

    对非 dict / 结构缺失（如测试替身 MagicMock、development 为 None）做防御，
    返回空列表而不抛异常——真实调用方总是传入 ``TaskInfo.model_dump()`` 或
    缓存反序列化得到的 dict。
    """
    return [text for text in map(_diff_of, _commits_of(task_data)) if text]


def _build_code_snippet(task_data: Any, *, include_removed: bool) -> str:
    """组装 code_snippet（各 commit 内新增段在前、删除段随后，整段以 \\n 拼接）。

    include_removed=False：仅新增行（修复后代码）——违规域用，对齐初筛命中面。
    include_removed=True：新增行 + 删除行（修复前代码）——结论域用，携带故障单
    自身的前置状态。

    extract_added_lines/extract_removed_lines 返回整段 str（行以 \\n 连接），
    故各 commit 的片段整段拼接——不可逐行迭代（str 迭代产生单字符，上下文全毁）。
    """
    parts: list[str] = []
    for diff in _iter_commit_diffs(task_data):
        added = extract_added_lines(diff)
        if added:
            parts.append(added)
        if include_removed:
            removed = extract_removed_lines(diff)
            if removed:
                parts.append(removed)
    return "\n".join(parts)


def build_violation_diff_content(task_data: Any) -> str:
    """初筛违规检测的 diff 证据文本（= 违规域 code_snippet，同一实现）。

    收口的第二份实现：`AnalysisPipeline._collect_diff_content` 曾自带一份
    `"\\n".join(extract_added_lines(c.diff) ...)`，与本模块 `_build_code_snippet
    (include_removed=False)` 同语义不同代码——rank-5 只把**复审侧**收敛到单一入口，
    **初筛侧**漏网。两份对"某 commit 无新增行"的处理不同（旧的一份留下空元素，即多出
    一个空行；本函数按段跳过），收敛后以此为唯一口径。

    Args:
        task_data: ``TaskInfo.model_dump(mode="json")`` 或缓存反序列化的 dict。
    """
    return _build_code_snippet(task_data, include_removed=False)


def _field(task_data: Any, key: str, default: str) -> str:
    """从 dict 取字符串字段（非 dict 返回 default，None 也回落到 default）。"""
    if not isinstance(task_data, dict):
        return default
    return task_data.get(key, default) or default


def _base_fault_info(task_data: Any) -> dict[str, Any]:
    """两个域共用的基础字段：task_id / title / description（description 截断）。"""
    return {
        "task_id": task_data.get("task_id", 0) if isinstance(task_data, dict) else 0,
        "title": _field(task_data, "title", ""),
        "description": _field(task_data, "description", "")[:_DESC_LIMIT],
    }


def build_violation_fault_info(task_data: Any) -> dict[str, Any]:
    """违规域复审上下文（code_snippet 仅新增行，对齐初筛 ViolationDetector 命中面）。

    Args:
        task_data: ``TaskInfo.model_dump(mode="json")`` 或缓存反序列化的 dict。
    """
    return {
        **_base_fault_info(task_data),
        "code_snippet": _build_code_snippet(task_data, include_removed=False),
    }


def build_conclusion_fault_info(
    task_data: Any, image_evidence: str = "", sql_evidence: str = ""
) -> dict[str, Any]:
    """结论域复审上下文（code_snippet 含新增+删除行，image_evidence/sql_evidence 透传）。

    Args:
        task_data: ``TaskInfo.model_dump(mode="json")`` 或缓存反序列化的 dict。
        image_evidence: 故障单截图 OCR（progress 顶层字段），辅助证据透传；
            缺失属常态，为空串时不污染锚定面。
        sql_evidence: 数据库脚本证据段（#51，``build_sql_evidence_text`` 产物），
            辅助证据透传；无脚本时为空串，不渲染空段。
    """
    return {
        **_base_fault_info(task_data),
        "code_snippet": _build_code_snippet(task_data, include_removed=True),
        "image_evidence": image_evidence or "",
        "sql_evidence": sql_evidence or "",
    }
