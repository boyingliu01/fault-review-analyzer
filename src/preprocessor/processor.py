from src.core.task_models import CodeReview, CommitInfo, TaskInfo
from src.preprocessor.models import ProcessedTask, TextSegment

_DIFF_PREVIEW_CHARS = 2000

# 生产环境里"真实证据类"片段；一个都没有时补一条占位，避免整块信息在向量里消失
_PRODUCTION_EVIDENCE_TYPES = ("symptom", "log", "stack_trace", "resolution")


def _simple_segment(task_id: int, seg_type: str, content: str, source: str) -> TextSegment:
    """最简单的一类片段：只有 type/content/source。"""
    return TextSegment(task_id=task_id, type=seg_type, content=content, metadata={"source": source})


def _indexed_segment(
    task_id: int, seg_type: str, content: str, source: str, index: int
) -> TextSegment:
    """带序号的一类片段（测试用例 / 缺陷 / 日志 / 堆栈）。"""
    return TextSegment(
        task_id=task_id,
        type=seg_type,
        content=content,
        metadata={"source": source, "index": index},
    )


def _commit_text(commit: CommitInfo) -> str:
    """把一次提交渲染成"提交信息 + 变更文件 + diff 预览"的文本块。"""
    text = f"提交: {commit.message}"
    if commit.changes:
        text += f"\n变更文件: {', '.join(commit.changes)}"
    if commit.diff:
        # 截取diff内容，避免文本过长
        diff_preview = commit.diff[:_DIFF_PREVIEW_CHARS]
        if len(commit.diff) > _DIFF_PREVIEW_CHARS:
            diff_preview += "\n... (diff内容已截断)"
        text += f"\n代码变更:\n```\n{diff_preview}\n```"
    return text


def _review_text(review: CodeReview) -> str:
    """把一次代码评审渲染成文本。"""
    text = f"代码评审: {'通过' if review.approved else '未通过'}"
    if review.comments:
        text += f"\n评审意见: {', '.join(review.comments)}"
    return text


class DataPreprocessor:
    def __init__(self, max_text_length: int = 8000):
        self.max_text_length = max_text_length

    def process(self, task: TaskInfo) -> ProcessedTask:
        segments = self._extract_segments(task)
        combined_text = self._combine_segments(segments)

        return ProcessedTask(
            task_id=task.task_id,
            segments=segments,
            combined_text=self._truncate_text(combined_text),
            metadata={
                "title": task.title,
                "status": task.status,
                "priority": task.priority,
                "create_time": task.create_time.isoformat() if task.create_time else None,
                "resolve_time": task.resolve_time.isoformat() if task.resolve_time else None,
            },
        )

    def _extract_doc_segments(self, task: TaskInfo, segments: list[TextSegment]) -> None:
        """单段文档类片段：标题 / 描述 / 需求 / 设计。"""
        candidates = (
            ("title", task.title, "task"),
            ("description", task.description, "task"),
            (
                "requirement",
                task.requirement.description if task.requirement else None,
                "requirement",
            ),
            (
                "design",
                task.design.design_document if task.design else None,
                "design",
            ),
        )
        for seg_type, content, source in candidates:
            if content:
                segments.append(_simple_segment(task.task_id, seg_type, content, source))

    def _extract_dev_segments(self, task: TaskInfo, segments: list[TextSegment]) -> None:
        """开发过程片段：提交记录 + 代码评审。"""
        dev = task.development
        if not dev:
            return
        for commit in dev.commits:
            segments.append(
                TextSegment(
                    task_id=task.task_id,
                    type="commit",
                    content=_commit_text(commit),
                    metadata={
                        "source": "commit",
                        "commit_id": commit.commit_id,
                        "author": commit.author,
                        "has_diff": bool(commit.diff),
                    },
                )
            )
        for review in dev.code_reviews:
            segments.append(
                TextSegment(
                    task_id=task.task_id,
                    type="code_review",
                    content=_review_text(review),
                    metadata={"source": "code_review", "reviewer": review.reviewer},
                )
            )

    def _extract_test_segments(self, task: TaskInfo, segments: list[TextSegment]) -> None:
        """测试阶段片段：测试用例 + 缺陷描述。"""
        testing = task.testing
        if not testing:
            return
        for i, test_case in enumerate(testing.test_cases):
            segments.append(_indexed_segment(task.task_id, "test_case", test_case, "testing", i))
        for i, defect in enumerate(testing.defects):
            segments.append(_indexed_segment(task.task_id, "defect", defect, "testing", i))

    def _append_indexed(
        self,
        segments: list[TextSegment],
        task_id: int,
        seg_type: str,
        source: str,
        items: list[str],
    ) -> None:
        """把一个字符串列表逐条追加为带序号的片段。"""
        for i, item in enumerate(items):
            segments.append(_indexed_segment(task_id, seg_type, item, source, i))

    def _append_labelled(
        self,
        segments: list[TextSegment],
        task_id: int,
        seg_type: str,
        prefix: str,
        value: str | None,
        source: str,
    ) -> None:
        """把"带中文前缀的标量字段"追加为片段（值为空则跳过）。"""
        if value:
            segments.append(_simple_segment(task_id, seg_type, f"{prefix}{value}", source))

    def _extract_production_segments(self, task: TaskInfo, segments: list[TextSegment]) -> None:
        """生产环境片段：现象 / 日志 / 堆栈 / 解决方案，外加兜底占位。

        ⚠️ 顺序必须保持 现象 → 日志 → 堆栈 → 解决方案：片段顺序会进
        `combined_text`，进而影响向量。
        """
        prod = task.production
        if not prod:
            return
        self._append_labelled(
            segments, task.task_id, "symptom", "故障现象: ", prod.symptoms, "production"
        )
        self._append_indexed(segments, task.task_id, "log", "production", prod.logs)
        self._append_indexed(segments, task.task_id, "stack_trace", "production", prod.stack_traces)
        self._append_labelled(
            segments, task.task_id, "resolution", "解决方案: ", prod.resolution, "production"
        )
        # 确保至少有一个生产相关的片段
        if not any(s.type in _PRODUCTION_EVIDENCE_TYPES for s in segments):
            segments.append(
                _simple_segment(task.task_id, "production", "生产环境信息", "production")
            )

    def _extract_segments(self, task: TaskInfo) -> list[TextSegment]:
        segments: list[TextSegment] = []
        self._extract_doc_segments(task, segments)
        self._extract_dev_segments(task, segments)
        self._extract_test_segments(task, segments)
        self._extract_production_segments(task, segments)
        return segments

    def _combine_segments(self, segments: list[TextSegment]) -> str:
        parts = []

        for segment in segments:
            parts.append(f"[{segment.type}]\n{segment.content}")

        return "\n\n".join(parts)

    def _truncate_text(self, text: str) -> str:
        if len(text) <= self.max_text_length:
            return text
        return text[: self.max_text_length] + "..."

    def process_batch(self, tasks: list[TaskInfo]) -> list[ProcessedTask]:
        """批量处理任务，保持与输入列表的一一对应关系。"""
        return [self.process(task) for task in tasks]
