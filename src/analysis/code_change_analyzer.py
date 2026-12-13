"""代码变更分析器 - 解析代码变更记录并提取关键信息"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from loguru import logger

from src.core.models import CodeChange

FILE_TYPE_MAP = {
    ".py": "python",
    ".java": "java",
    ".js": "javascript",
    ".ts": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".cpp": "cpp",
    ".c": "c",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".sql": "sql",
    ".xml": "xml",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".sh": "shell",
}

CODE_PATTERNS = {
    "database_connection": [
        r"getConnection\(\)",
        r"Connection\s+\w+\s*=",
        r"Statement\s+\w+\s*=",
    ],
    "exception_handling": [
        r"catch\s*\([^)]+\)\s*\{",
        r"throw\s+new",
        r"throws\s+\w+",
    ],
    "null_check": [
        r"if\s*\(\s*\w+\s*==\s*null\s*\)",
        r"Objects\.requireNonNull",
        r"Optional\.of",
    ],
    "concurrency": [
        r"synchronized\s*\(",
        r"new\s+Thread\(",
        r"ExecutorService",
        r"ConcurrentHashMap",
    ],
    "sql_injection": [
        r"\+\s*[\"'].*\%s",
        r"executeQuery\s*\(\s*[\"'].*\+",
    ],
}


# LLM 语义分析的提示词（system 与 user 分开，便于对跑逐字比对）
_SYSTEM_PROMPT = "你是一个代码审查专家，擅长分析代码变更并识别风险。请用简短的中文回答。"

_USER_PROMPT_TEMPLATE = """请分析以下代码变更，用简短的中文总结：
1. 这些变更的主要目的和功能
2. 涉及的技术领域（如数据库、API、并发、安全等）
3. 潜在的风险点

代码变更：
{combined}

请用3-5句话总结，重点关注变更的性质和风险。"""


class CodeChangeAnalyzer:
    """代码变更分析器 - 解析commit和diff，提取关键信息"""

    def __init__(self, llm_provider: Any | None = None) -> None:
        self._file_type_map = FILE_TYPE_MAP
        self._llm_provider = llm_provider

    @staticmethod
    def _commit_timestamp(raw: Any) -> datetime:
        """commit 的 timestamp 归一：字符串按 ISO 解析、datetime 直接用、其余取当前时间。

        解析失败也退回当前时间（旧实现的兜底）。
        """
        if isinstance(raw, datetime):
            return raw
        if not isinstance(raw, str):
            return datetime.now()
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now()

    @staticmethod
    def _to_code_change(commit: dict[str, Any], timestamp: datetime) -> CodeChange:
        """commit dict → CodeChange。"""
        return CodeChange(
            commit_id=commit.get("commit_id", ""),
            author=commit.get("author", ""),
            timestamp=timestamp,
            message=commit.get("message", ""),
            diff=commit.get("diff", ""),
            files_changed=commit.get("files_changed", []),
            branch=commit.get("branch", ""),
            repository=commit.get("repository", ""),
        )

    def parse_commits(self, commits: list[dict[str, Any]]) -> list[CodeChange]:
        """解析commit列表

        Args:
            commits: commit信息字典列表

        Returns:
            list[CodeChange]: 代码变更列表
        """
        result = []
        for commit in commits:
            try:
                timestamp = self._commit_timestamp(commit.get("timestamp", ""))
                result.append(self._to_code_change(commit, timestamp))
            except Exception as e:
                logger.warning(f"解析commit失败: {e}")
                continue

        return result

    def analyze_diff(self, diff: str) -> dict[str, Any]:
        """分析代码diff

        Args:
            diff: diff文本

        Returns:
            dict: diff分析结果
        """
        if not diff:
            return {
                "added_lines": 0,
                "removed_lines": 0,
                "modified_lines": 0,
                "files_added": 0,
                "files_removed": 0,
                "files_modified": 0,
            }

        added_lines = len(re.findall(r"^\+[^+]", diff, re.MULTILINE))
        removed_lines = len(re.findall(r"^-[^-]", diff, re.MULTILINE))

        # 支持多种 diff 格式:
        # git标准格式: +++ b/path/to/file
        # 内部平台格式: +++ path/to/file (latest)
        file_changes = set(
            re.findall(r"^\+\+\+ (?:b/)?(.*?)(?:\s+\(latest\))?$", diff, re.MULTILINE)
        )
        removed_files = set(re.findall(r"^--- (?:a/)?(.*?)(?:\s+\(head\))?$", diff, re.MULTILINE))
        # 排除 /dev/null（新增文件的旧端点）
        removed_files.discard("/dev/null")
        file_changes.discard("/dev/null")
        files_added = len(file_changes - removed_files)
        files_removed = len(removed_files - file_changes)
        files_modified = len(file_changes & removed_files)

        # 如果没有通过文件名匹配到，至少统计有变更的文件数
        if files_added + files_removed + files_modified == 0:
            # 通过 @@ hunk 头来估算文件数
            hunk_files = len(set(re.findall(r"^@@ .* @@", diff, re.MULTILINE)))
            if hunk_files > 0:
                files_modified = hunk_files

        return {
            "added_lines": added_lines,
            "removed_lines": removed_lines,
            "modified_lines": added_lines + removed_lines,
            "files_added": files_added,
            "files_removed": files_removed,
            "files_modified": files_modified,
        }

    def detect_file_types(self, files: list[str]) -> dict[str, str]:
        """检测文件类型

        Args:
            files: 文件路径列表

        Returns:
            dict: 文件路径到类型的映射
        """
        result = {}
        for file_path in files:
            ext = ""
            if "." in file_path:
                ext = "." + file_path.rsplit(".", 1)[1]
            result[file_path] = self._file_type_map.get(ext.lower(), "unknown")
        return result

    @staticmethod
    def _module_of(file_path: str) -> str | None:
        """单个文件路径 → 模块名；`tests/` 下的不算模块，返回 None。"""
        parts = file_path.replace("\\", "/").split("/")
        if len(parts) >= 2 and parts[0] == "src":
            return "/".join(parts[:2])
        if parts[0] != "tests":
            return parts[0]
        return None

    def identify_changed_modules(self, files: list[str]) -> list[str]:
        """识别变更模块

        Args:
            files: 文件路径列表

        Returns:
            list: 模块路径列表
        """
        modules = {self._module_of(f) for f in files}
        modules.discard(None)
        return sorted(modules)  # type: ignore[arg-type]

    def generate_change_summary(self, code_changes: list[CodeChange]) -> dict[str, Any]:
        """生成变更摘要

        Args:
            code_changes: 代码变更列表

        Returns:
            dict: 变更摘要
        """
        if not code_changes:
            return {
                "total_commits": 0,
                "total_files_changed": 0,
                "authors": [],
                "modules": [],
                "file_types": {},
            }

        all_files = []
        all_authors = set()
        for change in code_changes:
            all_files.extend(change.files_changed)
            if change.author:
                all_authors.add(change.author)

        file_types = self.detect_file_types(all_files)
        type_counts: dict[str, int] = {}
        for ftype in file_types.values():
            type_counts[ftype] = type_counts.get(ftype, 0) + 1

        modules = self.identify_changed_modules(all_files)

        return {
            "total_commits": len(code_changes),
            "total_files_changed": len(set(all_files)),
            "authors": sorted(all_authors),
            "modules": modules,
            "file_types": type_counts,
        }

    def extract_code_patterns(self, diff: str) -> list[dict[str, Any]]:
        """提取代码模式

        Args:
            diff: diff文本

        Returns:
            list: 检测到的代码模式列表
        """
        patterns_found = []

        for pattern_name, pattern_list in CODE_PATTERNS.items():
            for pattern in pattern_list:
                if re.search(pattern, diff, re.IGNORECASE):
                    patterns_found.append(
                        {
                            "type": pattern_name,
                            "pattern": pattern,
                            "matched": True,
                        }
                    )
                    break

        return patterns_found

    def analyze_code_changes(self, commits: list[dict[str, Any]]) -> dict[str, Any]:
        """综合分析代码变更

        Args:
            commits: commit信息列表

        Returns:
            dict: 综合分析结果
        """
        code_changes = self.parse_commits(commits)

        summary = self.generate_change_summary(code_changes)

        all_patterns = []
        all_diffs = []

        for change in code_changes:
            if change.diff:
                diff_analysis = self.analyze_diff(change.diff)
                all_diffs.append(diff_analysis)
                patterns = self.extract_code_patterns(change.diff)
                all_patterns.extend(patterns)

        total_added = sum(d.get("added_lines", 0) for d in all_diffs)
        total_removed = sum(d.get("removed_lines", 0) for d in all_diffs)

        return {
            "code_changes": code_changes,
            "summary": summary,
            "diff_stats": {
                "total_added": total_added,
                "total_removed": total_removed,
            },
            "detected_patterns": all_patterns,
        }

    @staticmethod
    def _diff_stats_text(diff_stats: dict[str, Any]) -> str | None:
        """增删行数段落；两边都是 0 时返回 None。"""
        added = diff_stats["total_added"]
        removed = diff_stats["total_removed"]
        return f"新增{added}行，删除{removed}行" if (added or removed) else None

    @staticmethod
    def _file_types_text(file_types: dict[str, int]) -> str | None:
        """文件类型分布段落；没有类型时返回 None。"""
        if not file_types:
            return None
        return "文件类型: " + ", ".join(f"{k}({v})" for k, v in file_types.items())

    @staticmethod
    def _modules_text(modules: list[str]) -> str | None:
        """变更模块段落；没有模块时返回 None。"""
        return f"变更模块: {', '.join(modules)}" if modules else None

    @staticmethod
    def _patterns_text(patterns: list[dict[str, Any]]) -> str | None:
        """代码模式段落；没有模式时返回 None。"""
        if not patterns:
            return None
        return "涉及代码模式: " + ", ".join({p["type"] for p in patterns})

    @classmethod
    def _summary_parts(
        cls, summary: dict[str, Any], diff_stats: dict[str, Any], patterns: list[dict[str, Any]]
    ) -> list[str]:
        """把变更统计拼成文本片段列表（每项一段）。"""
        if summary["total_commits"] <= 0:
            return []
        optional = [
            cls._diff_stats_text(diff_stats),
            cls._file_types_text(summary["file_types"]),
            cls._modules_text(summary["modules"]),
            cls._patterns_text(patterns),
        ]
        return [
            f"代码变更: {summary['total_commits']}次提交",
            f"涉及{summary['total_files_changed']}个文件",
            *(p for p in optional if p is not None),
        ]

    def generate_analysis_text(self, commits: list[dict[str, Any]]) -> str:
        """生成用于向量化和聚类的代码变更分析文本

        将代码变更的统计信息、模式检测结果等综合为一段文本，
        用于后续的embedding和聚类分析。

        Args:
            commits: commit信息列表

        Returns:
            str: 分析文本
        """
        result = self.analyze_code_changes(commits)
        # 注: LLM语义分析已移至pipeline._llm_analyze_code_diff()异步执行
        # 这里不再调用_llm_analyze_changes()，避免同步方法中无法await的问题
        parts = self._summary_parts(
            result["summary"], result["diff_stats"], result["detected_patterns"]
        )
        return "; ".join(parts) if parts else ""

    @staticmethod
    def _diff_preview(commit: dict[str, Any]) -> str | None:
        """单个 commit 的 diff 预览块；没有 diff 返回 None。"""
        diff = commit.get("diff", "")
        if not diff:
            return None
        return (
            f"Commit: {commit.get('message', '')}\n"
            f"Files: {', '.join(commit.get('files_changed', []))}\n"
            f"Diff preview:\n{diff[:1000]}"
        )

    def _build_llm_prompt(self, commits: list[dict[str, Any]]) -> str | None:
        """组装 LLM 分析 prompt；一条 diff 都没有时返回 None。"""
        blocks = [p for p in (self._diff_preview(c) for c in commits) if p is not None]
        if not blocks:
            return None
        combined = "\n---\n".join(blocks[:5])  # 限制输入量
        return _USER_PROMPT_TEMPLATE.format(combined=combined)

    def _invoke_provider(self, user_prompt: str) -> Any:
        """按 provider 签名调用 generate(system, user) 或 generate(prompt)。"""
        import inspect

        provider = self._llm_provider
        assert provider is not None  # 调用方 `_llm_analyze_changes` 已挡掉 None
        params = list(inspect.signature(provider.generate).parameters.keys())
        if "system" in params and "user" in params:
            return provider.generate(system=_SYSTEM_PROMPT, user=user_prompt)
        return provider.generate(user_prompt)

    @staticmethod
    def _resolve_coroutine(result: Any) -> Any:
        """同步方法里拿到的协程要跑起来；已在运行中的事件循环里无法同步等待。

        返回 `(是否成功, 结果)` —— 事件循环已在跑时返回 `(False, None)`。
        """
        import asyncio

        if not asyncio.iscoroutine(result):
            return True, result
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            logger.warning("LLM分析跳过: 已在异步事件循环中，无法同步等待")
            return False, None
        return True, asyncio.run(result)

    def _prepare_llm_prompt(self, commits: list[dict[str, Any]]) -> str | None:
        """前置检查 + prompt 组装；任一前置条件不满足就返回 None。"""
        provider = self._llm_provider
        if not provider or not hasattr(provider, "generate"):
            return None
        return self._build_llm_prompt(commits)

    def _llm_analyze_changes(self, commits: list[dict[str, Any]]) -> str:
        """使用LLM对代码变更进行语义分析

        Args:
            commits: commit信息列表（含diff）

        Returns:
            str: LLM分析结果摘要
        """
        user_prompt = self._prepare_llm_prompt(commits)
        if user_prompt is None:
            return ""
        try:
            ok, result = self._resolve_coroutine(self._invoke_provider(user_prompt))
            return str(result)[:500] if ok else ""
        except Exception as e:
            logger.warning(f"LLM分析失败: {e}")
            return ""
