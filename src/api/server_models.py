"""API 服务数据模型"""

from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, Field, field_validator

# 批量分析单次请求上限（G15: 从 50 提升到 1000，满足"支持 1000+ 故障单批量分析"）。
# 实际并发由 pipeline 的 max_concurrency（默认 10）约束，避免压垮下游 API。
MAX_BATCH_TASK_IDS: Final = 1000


class HealthResponse(BaseModel):
    """健康检查响应"""

    status: str = Field(..., description="服务状态")
    timestamp: datetime = Field(default_factory=datetime.now, description="时间戳")
    version: str = Field(default="0.1.0", description="服务版本")
    job_worker: bool = Field(default=False, description="本进程是否启用异步任务执行器")
    job_worker_lease: str = Field(
        default="disabled", description="异步任务执行器文件锁租约状态: disabled/held/released"
    )


class AnalyzeOptions(BaseModel):
    """分析选项"""

    include_code: bool = Field(default=True, description="是否包含代码变更")
    include_analysis: bool = Field(default=True, description="是否包含 LLM 分析")
    use_cache: bool = Field(default=True, description="是否使用缓存")
    use_llm: bool = Field(default=False, description="是否使用 LLM 分析")
    generate_labels: bool = Field(default=True, description="是否生成标签")
    analyze_root_cause: bool = Field(default=True, description="是否分析根因")
    analyze_root_cause_deep: bool = Field(default=False, description="是否进行深度根因分析")
    check_rules: bool = Field(default=True, description="是否检查规则")
    generate_report: bool = Field(default=True, description="是否生成报告")


class SingleAnalyzeRequest(BaseModel):
    """单个任务分析请求"""

    task_id: str | int = Field(..., description="任务ID")
    options: AnalyzeOptions = Field(default_factory=AnalyzeOptions, description="分析选项")


class BatchAnalyzeRequest(BaseModel):
    """批量分析请求"""

    task_ids: list[int] = Field(..., description="任务ID列表", min_length=1)
    options: AnalyzeOptions = Field(default_factory=AnalyzeOptions, description="分析选项")

    @field_validator("task_ids")
    @classmethod
    def deduplicate_task_ids(cls, task_ids: list[int]) -> list[int]:
        """Preserve the first occurrence of at most 50 unique task IDs."""
        unique_task_ids = list(dict.fromkeys(task_ids))
        if len(unique_task_ids) > MAX_BATCH_TASK_IDS:
            message = f"batch requests support at most {MAX_BATCH_TASK_IDS} unique task IDs"
            raise ValueError(message)
        return unique_task_ids


class LabelInfo(BaseModel):
    """标签信息"""

    name: str = Field(..., description="标签名称")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="置信度")
    category: str = Field(default="", description="标签类别")
    description: str = Field(default="", description="标签描述")


class RootCauseInfo(BaseModel):
    """根因信息（不含置信度：LLM 自评未校准，已按用户决策移除）"""

    cause_type: str = Field(..., description="根因类型")
    description: str = Field(..., description="根因描述")
    evidence: list[str] = Field(default_factory=list, description="证据列表")


class ViolationInfo(BaseModel):
    """违规信息"""

    rule_id: str = Field(..., description="规则ID")
    rule_name: str = Field(..., description="规则名称")
    severity: str = Field(..., description="严重程度")
    message: str = Field(..., description="违规消息")
    evidence: str = Field(default="", description="违规证据")


class SingleAnalyzeResponse(BaseModel):
    """单个任务分析响应"""

    task_id: str = Field(..., description="任务ID")
    status: str = Field(..., description="分析状态: pending/completed/failed")
    error: str = Field(default="", description="错误信息")

    # 分析结果
    labels: list[dict[str, Any]] = Field(default_factory=list, description="标签列表")
    root_causes: list[dict[str, Any]] = Field(default_factory=list, description="根因列表")
    deep_root_causes: dict[str, Any] = Field(default_factory=dict, description="深度根因分析结果")
    violations: list[dict[str, Any]] = Field(default_factory=list, description="违规列表")
    suggestions: list[str] = Field(default_factory=list, description="改进建议")
    report: str = Field(default="", description="分析报告")

    # 元数据
    analysis_time: float = Field(default=0.0, description="分析耗时(秒)")
    cached: bool = Field(default=False, description="是否来自缓存")


class BatchAnalyzeResponse(BaseModel):
    """批量分析响应"""

    total_requested: int = Field(..., description="请求的任务总数")
    total_completed: int = Field(..., description="完成的任务数")
    total_failed: int = Field(..., description="失败的任务数")
    results: list[SingleAnalyzeResponse] = Field(..., description="分析结果列表")
    analysis_time: float = Field(default=0.0, description="总分析耗时(秒)")


class ClusterInfo(BaseModel):
    """聚类信息"""

    cluster_id: int = Field(..., description="聚类ID")
    size: int = Field(default=0, description="聚类大小")
    label: str = Field(default="", description="聚类标签")
    keywords: list[str] = Field(default_factory=list, description="关键词列表")
    metadata: dict[str, Any] = Field(default_factory=dict, description="元数据")


class ClusterListResponse(BaseModel):
    """聚类列表响应"""

    total_clusters: int = Field(..., description="聚类总数")
    total_tasks: int = Field(..., description="任务总数")
    noise_count: int = Field(default=0, description="噪声点数量")
    clusters: list[ClusterInfo] = Field(default_factory=list, description="聚类列表")


class ClusterTaskInfo(BaseModel):
    """聚类中的任务信息"""

    task_id: str = Field(..., description="任务ID")
    title: str = Field(default="", description="任务标题")
    description: str = Field(default="", description="任务描述")
    similarity_score: float = Field(default=0.0, ge=0.0, le=1.0, description="相似度分数")


class ClusterDetailResponse(BaseModel):
    """聚类详情响应"""

    cluster_id: int = Field(..., description="聚类ID")
    size: int = Field(default=0, description="聚类大小")
    label: str = Field(default="", description="聚类标签")
    description: str = Field(default="", description="聚类描述")
    keywords: list[str] = Field(default_factory=list, description="关键词列表")
    tasks: list[ClusterTaskInfo] = Field(default_factory=list, description="任务列表")
    metadata: dict[str, Any] = Field(default_factory=dict, description="元数据")


class ReportResponse(BaseModel):
    """报告响应"""

    task_id: str = Field(..., description="任务ID")
    report_format: str = Field(default="html", description="报告格式: html/markdown/json")
    content: str = Field(..., description="报告内容")
    generated_at: datetime = Field(default_factory=datetime.now, description="生成时间")


class ErrorResponse(BaseModel):
    """错误响应"""

    error: str = Field(..., description="错误类型")
    message: str = Field(..., description="错误消息")
    detail: dict[str, Any] = Field(default_factory=dict, description="详细信息")
    timestamp: datetime = Field(default_factory=datetime.now, description="时间戳")


# ---------- 异步复盘任务（S3: /api/v1/reviews 端点族）----------


class ReviewJobOptions(BaseModel):
    """复盘任务选项（design.md §2.4：显式默认 = 完整复盘）"""

    use_cache: bool = Field(default=True, description="是否使用缓存")
    use_llm: bool = Field(default=True, description="是否使用 LLM 分析")
    generate_labels: bool = Field(default=True, description="是否生成标签")
    analyze_root_cause: bool = Field(default=True, description="是否分析根因")
    analyze_root_cause_deep: bool = Field(default=True, description="是否进行深度根因分析")
    check_rules: bool = Field(default=True, description="是否检查规则")
    match_standards: bool = Field(default=True, description="是否匹配研发规范")
    generate_report: bool = Field(default=True, description="是否生成报告")


class ReviewJobCreateRequest(BaseModel):
    """创建异步复盘任务请求"""

    task_ids: list[str | int] = Field(..., description="故障单号列表", min_length=1)
    conclusion_mode: str = Field(
        default="force",
        description="结论模式: force（强制重算并覆盖，默认）/ reuse（已有结论直接返回）",
    )
    options: ReviewJobOptions = Field(default_factory=ReviewJobOptions, description="复盘选项")
    callback_url: str | None = Field(default=None, description="终态回调 URL（可选）")
    batch_name: str | None = Field(default=None, description="批次名称（可选）")

    @field_validator("task_ids")
    @classmethod
    def limit_task_count(cls, task_ids: list[str | int]) -> list[str | int]:
        """受理上限与同步批量一致（G15: MAX_BATCH_TASK_IDS）。"""
        if len(task_ids) > MAX_BATCH_TASK_IDS:
            raise ValueError(f"batch requests support at most {MAX_BATCH_TASK_IDS} task IDs")
        return task_ids

    @field_validator("conclusion_mode")
    @classmethod
    def validate_conclusion_mode(cls, value: str) -> str:
        if value not in ("force", "reuse"):
            raise ValueError("conclusion_mode must be 'force' or 'reuse'")
        return value


class ReviewJobAcceptedResponse(BaseModel):
    """任务受理响应（202）"""

    job_id: str = Field(..., description="任务 ID")
    status: str = Field(..., description="任务状态")
    total: int = Field(..., description="故障单总数")
    created: bool = Field(..., description="是否新建（false = 幂等命中既有任务）")
    detected_template: str | None = Field(
        default=None, description="上传解析识别的模板（A/B）——仅 upload 端点返回"
    )
    skipped_rows_count: int = Field(
        default=0, description="解析时跳过的无效数据行数——仅 upload 端点返回"
    )


class ReviewJobStatusResponse(BaseModel):
    """任务状态响应（两层进度：job 级 total/done + task 级 counts）"""

    job_id: str = Field(..., description="任务 ID")
    status: str = Field(..., description="任务状态")
    total: int = Field(..., description="故障单总数")
    done: int = Field(..., description="已完成（终态）单数")
    conclusion_mode: str = Field(..., description="结论模式")
    batch_name: str | None = Field(default=None, description="批次名称")
    callback_state: str = Field(default="pending", description="回调状态")
    task_counts: dict[str, int] = Field(default_factory=dict, description="单级状态计数")
    created_at: str = Field(..., description="创建时间")
    updated_at: str = Field(..., description="更新时间")


class ReviewJobListResponse(BaseModel):
    """任务列表响应（分页）"""

    jobs: list[ReviewJobStatusResponse] = Field(default_factory=list, description="任务列表")
    total: int = Field(..., description="总数")
    page: int = Field(..., description="页码")
    page_size: int = Field(..., description="页大小")


class ReviewJobTaskResult(BaseModel):
    """任务内单条结果"""

    task_id: int = Field(..., description="故障单号")
    status: str = Field(..., description="单级状态")
    error: str | None = Field(default=None, description="错误信息")
    conclusion_source: str | None = Field(default=None, description="结论来源: fresh/reused")
    result_summary: dict[str, Any] = Field(default_factory=dict, description="结果摘要")


class ReviewJobResultResponse(BaseModel):
    """任务结果响应（仅终态可获取）"""

    job_id: str = Field(..., description="任务 ID")
    status: str = Field(..., description="任务状态")
    batch_name: str | None = Field(default=None, description="批次名称")
    tasks: list[ReviewJobTaskResult] = Field(default_factory=list, description="单级结果列表")


class CancelJobResponse(BaseModel):
    """取消受理响应（202）"""

    job_id: str = Field(..., description="任务 ID")
    status: str = Field(..., description="取消请求已受理（终态以查询为准）")
