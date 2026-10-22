"""Diff 文本处理工具。

规范违规检测只应针对"本次新增的代码"：unified diff 中的删除行（- 行）
是本次被移除的代码、上下文行（空格开头）是未变更的历史代码，混入检测
范围会把历史代码/已删除代码误判为本次引入的违规（如 11964851 的
"若加密"误报，词边界修复只解决了一半，另一半就是删除行混入）。
"""

from __future__ import annotations

import re

# unified diff 元数据行前缀（不参与内容检测）
_DIFF_META_PREFIXES: tuple[str, ...] = (
    "diff --git",
    "index ",
    "old mode ",
    "new mode ",
    "similarity index ",
    "dissimilarity index ",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
    "Binary files ",
    "GIT binary patch",
    "deleted file mode ",
    "new file mode ",
)

# hunk 头：@@ -l,c +l,c @@（行尾可带函数上下文）
_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")

# 测试/mock 文件特征：目录段（__tests__/test/tests/mocks/fixtures/spec/e2e）
# 或 jest 风格后缀（.test.js / .spec.ts 等）。其中的 mock 凭证、示例值
# 不部署到生产，不构成"敏感信息硬编码"等生产环境违规。
_TEST_FILE_PATTERN = re.compile(
    r"(?:^|/)(?:__tests?__|tests?|mocks?|fixtures?|spec|e2e)(?:/|$)"
    r"|\.(?:test|spec)\.[^.]+$",
    re.IGNORECASE,
)


def is_test_file(file_path: str) -> bool:
    """判断文件是否为测试/mock 文件（如 __tests__/DeepLink.test.js）。"""
    if not file_path:
        return False
    return bool(_TEST_FILE_PATTERN.search(file_path.replace("\\", "/")))


def _parse_diff_new_path(line: str) -> str:
    """解析 ``+++ b/path/to/file`` 行中的文件路径。"""
    path = line[len("+++ ") :].strip().strip('"')
    if path.startswith("b/"):
        path = path[2:]
    if path == "/dev/null":
        return ""
    return path


def _flush_segment(segments: list[tuple[str, str]], path: str, buf: list[str]) -> None:
    """把当前文件段的缓冲落成一个 (path, 新增行) 条目；新增行为空则丢弃。"""
    if not buf:
        return
    added = extract_added_lines("\n".join(buf))
    if added:
        segments.append((path, added))
    buf.clear()


def _non_unified_fallback(diff_text: str) -> list[tuple[str, str]] | None:
    """非 unified diff 的退化结果；是 unified diff 时返回 None。

    空文本返回 ``[]``（无文件段），非 unified diff 返回 ``[("", 原文)]``。
    """
    if not diff_text:
        return []
    if not _looks_like_unified_diff(diff_text):
        return [("", diff_text)]
    return None


def iter_added_lines_by_file(diff_text: str) -> list[tuple[str, str]]:
    """按文件段拆分 unified diff，返回 ``(文件路径, 该文件新增行)`` 列表。

    用于需要文件上下文的检测（如跳过测试/mock 文件）。非 unified diff
    文本返回 ``[("", 原文)]``——此类文本没有文件语义，调用方不应按
    路径跳过。新增行为空的文件段不返回。
    """
    fallback = _non_unified_fallback(diff_text)
    if fallback is not None:
        return fallback

    segments: list[tuple[str, str]] = []
    current_path = ""
    current_buf: list[str] = []

    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            _flush_segment(segments, current_path, current_buf)
            current_path = _parse_diff_new_path(line)
        elif not line.startswith("--- "):
            # "--- " 行属于即将开始的新文件段，不进缓冲
            current_buf.append(line)
    _flush_segment(segments, current_path, current_buf)
    return segments


def _looks_like_unified_diff(text: str) -> bool:
    """判断文本是否为 unified diff 格式（而非裸代码片段/普通文本）。"""
    for line in text.splitlines():
        if line.startswith("diff --git ") or _HUNK_HEADER.match(line):
            return True
    return False


def _is_skippable_meta(line: str) -> bool:
    """diff 元数据行（文件头 / hunk 头 / index 等 / "\\ No newline"）不参与提取。"""
    return (
        line.startswith(("--- ", "+++ "))
        or _HUNK_HEADER.match(line) is not None
        or line.startswith(_DIFF_META_PREFIXES)
        or line.startswith("\\")
    )


def _is_content_line(line: str, prefix: str) -> bool:
    """该行是否为需要提取的内容行（非空、非元数据、以指定前缀开头）。"""
    if not line:
        return False
    if _is_skippable_meta(line):
        return False
    return line.startswith(prefix)


def _extract_prefixed_lines(diff_text: str, prefix: str) -> str:
    """提取以 `prefix` 开头的内容行并去掉该前缀（其余行一律跳过）。

    非 unified diff 文本原样返回——调用方传入的此类文本本身没有 diff 语义，
    不应被过滤。
    """
    if not diff_text or not _looks_like_unified_diff(diff_text):
        return diff_text
    return "\n".join(line[1:] for line in diff_text.splitlines() if _is_content_line(line, prefix))


def extract_added_lines(diff_text: str) -> str:
    """从 unified diff 中提取新增行（+ 行）。

    处理规则：
    - 跳过 diff 元数据行（diff --git/index/---/+++/@@ 等）
    - 跳过删除行（- 行）与上下文行（空格开头）
    - 保留新增行并去掉行首的 ``+`` 前缀

    若文本不是 unified diff（如裸代码片段、commit message），则原样
    返回——调用方传入的此类文本本身没有 diff 语义，不应被过滤。
    """
    return _extract_prefixed_lines(diff_text, "+")


def extract_removed_lines(diff_text: str) -> str:
    """从 unified diff 中提取删除行（- 行，即修复前代码）。

    处理规则与 extract_added_lines 对称：
    - 跳过 diff 元数据行（diff --git/index/---/+++/@@ 等）
    - 跳过新增行（+ 行）与上下文行（空格开头）
    - 保留删除行并去掉行首的 ``-`` 前缀

    ⚠️ ``"--- "`` 是文件元数据行，虽以 ``-`` 开头但不是删除行——由
    `_is_skippable_meta` 在判断前缀**之前**处理掉。

    若文本不是 unified diff（如裸代码片段、commit message），则原样
    返回——调用方传入的此类文本本身没有 diff 语义，不应被过滤。
    """
    return _extract_prefixed_lines(diff_text, "-")
