"""CodeAnalysisHandler — responsible for code change analysis and violation pre-screen.

Issue: #13 — Pipeline 拆分重构（Stage C）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.review.material import build_violation_diff_content
from src.core.models import DegradationNote

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.api.models import CommitInfo, TaskInfo


def to_analysis_commits(commits: list[CommitInfo]) -> list[dict[str, Any]]:
    """`CommitInfo` → `CodeChangeAnalyzer` 期望的 dict 形态（全仓唯一一份）。

    这段 8 键映射曾同时写在 `pipeline._analyze_code_changes` 与聚类侧各一份
    （逐字重复），字段改名（``changes`` → ``files_changed``）与时间序列化都在两处
    各做一遍；聚类的"代码变更增强文本"与代码分析本就该看同一份提交视图。

    `diff_scope` / `diff_unreliable` / `code_changes` 是 #52 加的：diff 的**来源口径**
    与**可信度**必须跟着证据一起走到产物（`build_analysis` 的 `diff_provenance` 读它们），
    否则 `diff_stats` 那个失真的删除行数会被当成事实。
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
            "diff_scope": commit.diff_scope,
            "diff_unreliable": commit.diff_unreliable,
            "code_changes": [change.model_dump(mode="json") for change in commit.code_changes],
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

    @staticmethod
    def has_raw_diff(commits_data: list[dict[str, Any]]) -> bool:
        """是否有**任一 commit 带原始 diff**（#29 的 LLM 语义分析门槛）。

        与 `collect_diff_content` 是**两个不同的门槛**，不要合并——两者需要的证据不同：

        - `collect_diff_content` 只含新增行 → 违规初筛的证据面（"本次引入了什么代码"）；
        - 本方法看原始 diff（含删除行）→ LLM 语义分析的证据面。

        `llm_analyze_code_diff` 的 prompt 明确要求"区分'删除代码'和'将代码移入条件分支'
        是完全不同的操作"，而 `extract_added_lines` 对纯删除 diff 返回 `""` ⇒ 过去
        "删除引入的故障"（删掉判空 / 删掉事务注解）一次都没被 LLM 看过。入参本就是
        原始 diff 列表，这里只判"有没有可看的东西"。
        """
        return any(
            isinstance(commit.get("diff"), str) and commit["diff"].strip()
            for commit in commits_data
        )

    def build_analysis(
        self, commits_data: list[dict[str, Any]], llm_analysis: str
    ) -> dict[str, Any]:
        """组装 `result.code_change_analysis`（diff 统计 + 模式检测 + 文本 + LLM 结论）。

        `analysis_text` 是人读摘要、`llm_analysis` 同时单列一份：报告侧两者都要用，
        把 LLM 文本只并进摘要会让机器可读输出丢掉它。

        **diff 口径与可信度一并落进产物**（#52 AC2/AC3）：`diff_stats` 是"我算出来
        删了多少行"，但读的人还需要知道"这份 diff 是哪来的、可不可信"——
        否则 `total_removed=1573` 会被当成事实（实测 11802887 真实只删 1 行）。
        口径与可信度由 `client.get_commits()` 判定（那边是唯一知道服务端返回形状的地方），
        经 commit 视图的 `diff_scope` / `diff_unreliable` 透传到这里。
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
            **self.diff_provenance(commits_data),
        }

    @staticmethod
    def _first_scope(commits_data: list[dict[str, Any]]) -> str:
        """第一个非空 diff_scope（跨提交聚合时取基线代表）。"""
        return next((c.get("diff_scope") or "" for c in commits_data if c.get("diff_scope")), "")

    @staticmethod
    def _change_reason(change: Any) -> str:
        """单个 code_change 的不可信原因（非 dict / 缺失 → 空串）。"""
        if not isinstance(change, dict):
            return ""
        return change.get("diff_unreliable_reason") or ""

    @classmethod
    def _unreliable_reasons(cls, unreliable_commits: list[dict[str, Any]]) -> list[str]:
        """收集不可信原因，去重保序。"""
        # dict 保插入序：既去重又不丢"首次出现"的顺序
        seen = dict.fromkeys(
            reason
            for commit in unreliable_commits
            for change in commit.get("code_changes") or []
            if (reason := cls._change_reason(change))
        )
        return list(seen)

    @staticmethod
    def _excluded_path(change: Any) -> str:
        """单个 code_change 被排除时的文件名；非 dict / 不可信 / 无文件名 → 空串。"""
        if isinstance(change, dict) and change.get("diff_unreliable"):
            return str(change.get("file_path") or "")
        return ""

    @classmethod
    def _unreliable_paths(cls, commit: dict[str, Any]) -> list[str]:
        """单个 commit 里被排除的文件名（无文件名时忽略）。"""
        return [
            path
            for change in commit.get("code_changes") or []
            if (path := cls._excluded_path(change))
        ]

    @classmethod
    def unreliable_diff_files(cls, commits_data: list[dict[str, Any]]) -> list[str]:
        """被排除出分析链路的文件（`diff_unreliable=true` 的 code_changes 文件名）。

        去重保序：同一文件在多个 commit 里出现只列一次。
        """
        return list(
            dict.fromkeys(path for commit in commits_data for path in cls._unreliable_paths(commit))
        )

    @staticmethod
    def diff_provenance(commits_data: list[dict[str, Any]]) -> dict[str, Any]:
        """diff 的**来源口径 + 可信度**（#52 AC2/AC3 的数据侧）。

        两个键都是有信息量的**正面陈述**，不是只在出错时才出现的标记：

        - `diff_scope`：这份 diff 的基线是什么（`branch-aggregate <head8>..<last8>`
          或 `unknown`）。留空会让读的人默认它是"修复提交的单次 diff"。
        - `diff_unreliable` / `diff_unreliable_reason`：含 `operType=modify` 而
          `latestContent` 为空的文件时置真，说明 `diff_stats` 里的删除行数**不是事实**
          （实测 11802887：真实 3 插入 1 删除，产物 0 插入 1573 删除）。
        - `diff_unreliable_files`：这些文件已从 `commit.diff`（即 diff_stats、模式检测、
          违规初筛与 LLM 输入）中排除，产物需要让人知道排除了哪些文件（#84）。

        没有 commit 时返回空 scope、False 与空列表——"没代码变更"与"有变更但不可信"
        必须分得开。
        """
        if not commits_data:
            return {
                "diff_scope": "",
                "diff_unreliable": False,
                "diff_unreliable_reason": "",
                "diff_unreliable_files": [],
            }
        unreliable_commits = [c for c in commits_data if c.get("diff_unreliable")]
        # 文件级是排除动作的单一事实来源：commit 级标记若与文件级不一致，
        # 以"确实被排除了哪些文件"为准，避免模板因 flag 为假而静默丢掉列表。
        files = CodeAnalysisHandler.unreliable_diff_files(commits_data)
        return {
            "diff_scope": CodeAnalysisHandler._first_scope(commits_data),
            "diff_unreliable": bool(unreliable_commits) or bool(files),
            "diff_unreliable_reason": "; ".join(
                CodeAnalysisHandler._unreliable_reasons(unreliable_commits)
            ),
            "diff_unreliable_files": files,
        }

    def _detector_or_raise(self) -> Any:
        """返回 ViolationDetector；未装配时抛 RuntimeError。"""
        detector = self._violation_detector_factory() if self._violation_detector_factory else None
        if detector is None:
            msg = "CodeAnalysisHandler 缺少 ViolationDetector 依赖装配"
            raise RuntimeError(msg)
        return detector

    @staticmethod
    def _violation_from_detail(detail: dict[str, Any]) -> dict[str, Any]:
        """`rule_details` 项 → 统一 violation 字典（逐规则对齐）。"""
        return {
            "rule_id": detail.get("rule_id", ""),
            # 展示用可读名称（中文描述），对齐 RulesEngine 路径
            "rule_name": detail.get("description", ""),
            "severity": "warning",
            "message": detail.get("description", ""),
            "evidence": detail.get("evidence", []),
        }

    @staticmethod
    def _split_rule_label(rule_label: str) -> tuple[str, str]:
        """`"J000066:empty_catch"` → `("J000066", "empty_catch")`；无冒号时 id 为空。"""
        parts = rule_label.split(":", 1) if ":" in rule_label else ["", rule_label]
        if len(parts) > 1:
            return parts[0], parts[1]
        return "", parts[0]

    def _violation_from_label(self, rule_label: str, detection: Any) -> dict[str, Any]:
        """`violated_rules` 项 → 统一 violation 字典（无 rule_details 时的回退口径）。"""
        rule_id, rule_name = self._split_rule_label(rule_label)
        return {
            "rule_id": rule_id,
            "rule_name": rule_name,
            "severity": "warning",
            "message": detection.violation_type or "",
            "evidence": [detection.evidence] if detection.evidence else [],
        }

    def _violations_of(self, detection: Any) -> list[dict]:
        """把 ViolationDetection 转成统一的 violation 字典列表。"""
        # 优先用 rule_details（逐规则对齐）：旧实现所有规则共用
        # violation_types[0] 作为 message，多规则命中时 message 与
        # rule_id 错位（如 SEC-J00033 显示"非线程安全集合"）。
        if detection.rule_details:
            return [self._violation_from_detail(d) for d in detection.rule_details]
        return [self._violation_from_label(label, detection) for label in detection.violated_rules]

    def detect_violations(self, diff_content: str, task_data: TaskInfo) -> list[dict]:
        """用 ViolationDetector 做规范违规初筛（候选，后续由 Delphi 复审裁决）。

        Args:
            diff_content: 新增行拼成的证据文本
            task_data: 任务信息

        Returns:
            违规列表，每项包含rule_id/rule_name/severity/message/evidence
        """
        detector = self._detector_or_raise()
        fault_info = {
            "task_id": getattr(task_data, "task_id", 0),
            "title": getattr(task_data, "title", ""),
            "description": getattr(task_data, "description", ""),
            "code_snippet": diff_content,
        }
        detection = detector.detect(fault_info)
        if not detection.is_violation:
            return []
        return self._violations_of(detection)

    @staticmethod
    def _commit_summary(commit: dict[str, Any]) -> str | None:
        """单个 commit 的摘要文本；无 diff 时返回 None（不计入）。"""
        diff = commit.get("diff", "")
        if not diff:
            return None
        return (
            f"Commit: {commit.get('message', '')}\n"
            f"Files: {', '.join(commit.get('files_changed', []))}\n"
            f"Diff preview:\n{diff[:3000]}"
        )

    @classmethod
    def _diffs_summary(cls, commits: list[dict[str, Any]]) -> list[str]:
        """各 commit 的摘要（跳过无 diff 的），最多取前 5 个。"""
        summaries = [s for s in (cls._commit_summary(c) for c in commits) if s]
        return summaries[:5]

    @staticmethod
    def _llm_diff_prompts(combined: str) -> tuple[str, str]:
        """返回 (system, user) 两个 prompt。"""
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
        return system_prompt, user_prompt

    @staticmethod
    def _note_llm_failure(degradations: list[DegradationNote] | None) -> None:
        """登记"LLM 语义分析没成功"这条降级（#32）。"""
        if degradations is None:
            return
        # reason 不写异常消息本体（#32 文案边界：e 可能带 URL/密钥/SQL 原文，
        # 与 run_single 兜底同一掩蔽判据）——这里只声明"这一步没成功"。
        degradations.append(
            DegradationNote(
                step="code_analysis.llm_diff_summary",
                reason="LLM 代码变更语义分析调用失败，本次无 LLM 摘要",
                impact="代码变更分析只剩规则/diff 统计部分，缺 LLM 语义结论",
            )
        )

    async def llm_analyze_code_diff(
        self,
        commits: list[dict[str, Any]],
        degradations: list[DegradationNote] | None = None,
    ) -> str:
        """异步调用LLM分析代码变更diff。

        独立成方法（而非塞进 `CodeChangeAnalyzer.generate_analysis_text`）的原因是
        那边是同步方法，无法 await 异步 LLM 调用。

        **门槛逻辑不在此处**（`provider is None` / 无 diff 就返回空串是既有语义，
        属 #29 的写面）；本方法只补一件事：LLM 调用**异常**导致返回空串时登记降级
        （#32）——否则产物里 `llm_analysis` 为空与"这单没有代码分析"完全同形。

        Args:
            commits: commit信息列表（含diff）
            degradations: 降级登记回写通道（`PipelineResult.degradations`）。

        Returns:
            LLM分析结果摘要（最多500字符）
        """
        provider = self._resolve_llm_provider()
        if provider is None:
            return ""
        summaries = self._diffs_summary(commits)
        if not summaries:
            return ""
        system_prompt, user_prompt = self._llm_diff_prompts("\n---\n".join(summaries))
        try:
            result = await provider.generate(system=system_prompt, user=user_prompt)
            return str(result)[:500]
        except Exception as e:  # noqa: BLE001 LLM 摘要只是加速人工阅读，失败返回空串由规则引擎结论兜底
            logger.warning(f"LLM代码分析失败: {e}")
            self._note_llm_failure(degradations)
            return ""
