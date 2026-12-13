import warnings

from pydantic import BaseModel, Field, field_validator

#: 复盘分析类调用的推荐温度上限（**建议**，非硬约束）。
#: AGENTS.md / CLAUDE.md 曾把它写成"必须 < 0.2"，但代码只卡 `[0,1]`——文档与代码不一致
#: （与已删的 `llm.provider` #28 同族："能骗人的配置面"）。#62 选**方案 B**：
#: 保留 `[0,1]` 区间不阻断既有部署，但在越界时发 WARNING 让不一致**可见**。
#: 收紧为 `lt=0.2`（方案 A）会让显式配了高温的在产部署直接起不来，属需另行裁定的策略变更。
RECOMMENDED_MAX_TEMPERATURE = 0.2


def _warn_if_temperature_high(value: float, *, where: str) -> float:
    """温度 ≥ 建议上限时发 `UserWarning`（不阻断），返回原值。

    ⚠️ 用 `warnings.warn` 而非 loguru：#35 已定案"校验器不打日志"（`ConfigValidator` 零日志，
    且 `manager.load()` 跑在 `setup_logging()` **之前**）。`warnings` 是与日志系统解耦的
    标准通道，不受 `LOG_FORMAT` 约束，测试可用 `pytest.warns` 断言。
    """
    if value >= RECOMMENDED_MAX_TEMPERATURE:
        warnings.warn(
            f"{where}.temperature={value} 达到/超过复盘分析类调用的建议上限 "
            f"{RECOMMENDED_MAX_TEMPERATURE}（AGENTS.md/CLAUDE.md 口径）。高温度会让根因结论把"
            "「修复动作」脑补成「设计缺陷」（实测 900001）。本次不阻断（#62 方案 B），"
            f"但请确认这是有意为之；要强制拒绝请走方案 A（收紧为 lt={RECOMMENDED_MAX_TEMPERATURE}）。",
            stacklevel=3,
        )
    return value


class APIConfig(BaseModel):
    base_url: str = Field(default="", description="API基础URL")
    timeout: int = Field(default=30, ge=1, description="请求超时时间(秒)")
    retry: int = Field(default=3, ge=0, le=10, description="重试次数")
    api_key: str = Field(default="", description="API认证token")
    rate_limit_qps: float = Field(
        default=0.0, ge=0.0, description="API请求速率限制(QPS)，0表示不限制"
    )
    api_path_prefix: str = Field(
        default="/portal/ai-gateway/devspace/rpc/v3/work-item", description="API路径前缀"
    )
    # #83：故障单描述里的 `${tenantCosEndpoint}` 占位符要拼成真实 URL 才能下载。
    # 空 = 回退 `base_url` 的 origin（内部平台与图片服务同源是本仓实测的部署形态）；
    # 两者都空时图片链路不发任何请求，只登记一条"未配置图片服务地址"降级——
    # 而不是向某个示例域名发请求、再把 DNS 失败当成"读图失败"。
    cos_endpoint: str = Field(default="", description="图片服务(COS)端点；空=取 base_url 的 origin")

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str) -> str:
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v

    @field_validator("cos_endpoint")
    @classmethod
    def validate_cos_endpoint(cls, v: str) -> str:
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("cos_endpoint must start with http:// or https://")
        return v

    @field_validator("timeout")
    @classmethod
    def validate_timeout(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("timeout must be greater than 0")
        return v


class LLMConfig(BaseModel):
    """LLM 通道配置。

    **没有 `provider` 字段**（#28）：它曾经存在，但 `create_llm_provider()` 从不读它——
    一律返回 `OpenAILLMProvider`，真实端点完全由 `base_url` 决定。全仓唯一"读者"是
    `fault-analyzer config list` 的展示行，于是它是个纯粹的装饰字段：配
    `LLM_PROVIDER=definitely-not-a-real-provider` 照跑不误，而读配置的人会以为
    换供应商只需改这一项。

    对照组 `embedding.provider` 是**真分发**（`src/embedding/generator.py` 按
    openai/zhipu/sentence-transformers/local/volcengine 分支 + 本文件的白名单校验），
    所以那个字段保留。

    处置口径是"少一个能骗人的配置面，比留着更诚实"：当前所有目标模型都走 OpenAI
    兼容网关，因此删字段而不是补一层只有一种实现的分发。要接非 OpenAI 兼容的供应商，
    届时连同真实分发一起加回来，并有"配置取值 ↔ 实际行为"的测试钉住。
    """

    # 默认取 local-qwen3.8-27b（2026-10-27 三模型端到端实测裁定：6/6 全正常、
    # 零静默缺口、保留根因最多；deepseek-v4-flash 有 1 次标签全空，qwen3.8-flash
    # 有 3 次结论被复审全撤）。理由与复测方法见 config/config.yaml 的 llm.model 注释。
    model: str = Field(default="local-qwen3.8-27b", description="模型名称")
    # #83：读图模型此前写死在 `image_evidence.DEFAULT_VISION_MODEL`，网关没挂该模型
    # 或换多模态模型时，图片下载成功也读不出内容（22/22 全失败的根因之一）。
    # 空 = 用 `DEFAULT_VISION_MODEL`（保留既有默认）；自检"视觉读图"席位与运行链路
    # 共用这一取值（`model_seats` / `image_evidence`），两处不会再各说各话。
    vision_model: str = Field(default="", description="视觉读图模型名（空=内置默认）")
    api_key: str = Field(default="", description="API密钥")
    # 默认 0.1：AGENTS.md / .env.example / config.yaml / llm_provider.py 四处口径
    # 一致，只有这里曾写 0.2——不配 llm 段时静默用高一度（0.7 曾导致 900001
    # 把修复动作脑补成设计缺陷）。
    # ⚠️ #62 方案 B：区间保持 [0,1] **不阻断**既有部署，但 ≥ 建议上限 0.2 时发 WARNING
    # （见 `_warn_if_temperature_high`），消除"文档说必须 <0.2、代码不管"的说谎。
    temperature: float = Field(default=0.1, ge=0.0, le=1.0, description="温度参数")
    max_tokens: int = Field(default=4096, ge=1, le=128000, description="最大token数")
    base_url: str = Field(default="", description="API基础URL(可选)")
    # #87：复盘链路会把故障单原文/diff/截图发给模型，而同一网关上既有本地部署席位
    # 也有按量计费的商用渠道。默认只允许本地部署席位，且"目录不可达/归属未声明"
    # 不算合规（fail-closed）；确需外部渠道时显式设 `REQUIRE_INTERNAL_MODEL=false`，
    # 入口会在产物 degradations 里落一条放行事实。
    require_internal_model: bool = Field(
        default=True,
        description="只允许使用本地部署席位（外部渠道或无法核对归属时拒绝启动）",
    )
    internal_model_owners: list[str] = Field(
        default_factory=lambda: ["本地部署模型", "LOCAL"],
        description="视为本地部署的网关归属标记（匹配目录的 owned_by 或 vendor）",
    )

    @field_validator("temperature")
    @classmethod
    def _check_temperature(cls, v: float) -> float:
        return _warn_if_temperature_high(v, where="llm")


class EmbeddingConfig(BaseModel):
    provider: str = Field(default="local", description="Embedding服务提供商")
    model: str = Field(default="local-bge-m3", description="模型名称")
    api_key: str = Field(default="", description="API密钥")
    base_url: str = Field(default="", description="API基础URL(可选)")
    batch_size: int = Field(default=100, ge=1, le=512, description="批量嵌入时的最大文本条数")

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, v: str) -> str:
        allowed = [
            "openai",
            "bge",
            "m3e",
            "codebert",
            "zhipu",
            "local",
            "volcengine",
            # `custom` = 任意 OpenAI 兼容网关：配 base_url 使用。
            # 白名单只防打错字，**不该枚举具体网关名**——否则用户接自家网关
            # 就得改源码（配置问题变成改代码问题）。
            "custom",
            "sentence-transformers",
        ]
        if v not in allowed:
            raise ValueError(f"provider must be one of {allowed}")
        return v


class ClusteringConfig(BaseModel):
    algorithm: str = Field(default="hdbscan", description="聚类算法")
    min_cluster_size: int = Field(default=5, ge=2, description="最小聚类大小")
    min_samples: int = Field(default=3, ge=1, description="最小样本数")
    metric: str = Field(default="cosine", description="距离度量")

    @field_validator("algorithm")
    @classmethod
    def validate_algorithm(cls, v: str) -> str:
        allowed = ["hdbscan", "kmeans", "dbscan"]
        if v not in allowed:
            raise ValueError(f"algorithm must be one of {allowed}")
        return v

    @field_validator("metric")
    @classmethod
    def validate_metric(cls, v: str) -> str:
        allowed = ["cosine", "euclidean", "manhattan"]
        if v not in allowed:
            raise ValueError(f"metric must be one of {allowed}")
        return v


class CacheConfig(BaseModel):
    enabled: bool = Field(default=True, description="是否启用缓存")
    ttl: int = Field(default=86400, ge=0, description="缓存过期时间(秒)")
    storage: str = Field(default="sqlite", description="存储类型")
    db_path: str = Field(default="./data/cache/cache.db", description="缓存数据库路径")

    @field_validator("storage")
    @classmethod
    def validate_storage(cls, v: str) -> str:
        allowed = ["sqlite", "file", "memory"]
        if v not in allowed:
            raise ValueError(f"storage must be one of {allowed}")
        return v


class RulesConfig(BaseModel):
    builtin_enabled: bool = Field(default=True, description="是否启用内置规范")
    custom_paths: list[str] = Field(default_factory=list, description="自定义规范路径")


class OutputConfig(BaseModel):
    format: str = Field(default="markdown", description="输出格式")
    directory: str = Field(default="./output/", description="输出目录")

    @field_validator("format")
    @classmethod
    def validate_format(cls, v: str) -> str:
        allowed = ["markdown", "html", "json"]
        if v not in allowed:
            raise ValueError(f"format must be one of {allowed}")
        return v


class LoggingConfig(BaseModel):
    """日志装配参数，`src.utils.logger.setup_logging()` 的唯一来源（#12）。

    `format` 的语义是"选哪种内置形态"，不再是裸 loguru 格式串：裸串既表达不了 DEV/PROD
    之分，也从来没有读者（本类此前在 src/ 与 scripts/ 零消费，正是 M5-3 判过的"配置面为假"），
    留着只会让人以为改它就有效。取值集合与 `setup_logging` 的常量由
    `tests/utils/test_logger.py` 的契约锁对齐，防两处漂移。
    """

    level: str = Field(default="INFO", description="日志级别")
    format: str = Field(
        default="console",
        description="日志形态：console（DEV，彩色单行）| json（PROD，每行一条 JSON）",
    )
    file: str | None = Field(default=None, description="日志文件路径")

    @field_validator("level")
    @classmethod
    def validate_level(cls, v: str) -> str:
        allowed = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        v_upper = v.upper()
        if v_upper not in allowed:
            raise ValueError(f"level must be one of {allowed}")
        return v_upper

    @field_validator("format")
    @classmethod
    def validate_format(cls, v: str) -> str:
        allowed = ["console", "json"]
        v_lower = v.lower()
        if v_lower not in allowed:
            raise ValueError(f"format must be one of {allowed}")
        return v_lower


class ReviewerConfig(BaseModel):
    """单个 Delphi 评审专家配置。"""

    persona: str = Field(default="strict_rule_checker", description="评审视角标识")
    model: str = Field(default="", description="覆盖主LLM模型名（空=继承主配置）")
    base_url: str = Field(default="", description="覆盖LLM base_url（空=继承主配置）")
    api_key: str = Field(default="", description="覆盖API密钥（空=继承主配置）")
    temperature: float = Field(default=0.1, ge=0.0, le=1.0, description="评审温度")

    @field_validator("temperature")
    @classmethod
    def _check_temperature(cls, v: float) -> float:
        # 评审专家也是复盘分析类调用，同 #62 方案 B：越界发警告不阻断。
        return _warn_if_temperature_high(v, where="review.experts[]")


class ConclusionReviewConfig(BaseModel):
    """结论域 Delphi 复审配置（复盘根因结论 confirmed/refuted 复核）。

    三专家交叉评审（事实核对 + 修复/引入判定 + 严重度/影响范围裁定）。

    ⚠️ 默认 `model=""` = **继承 `llm.model`**（`ReviewerConfig.model` 的既定语义），
    #80 起不再硬编码公司网关的模型名：写死 `local-*` 会让别的团队用自己的网关时
    专家调用全部 404，复审整体兜底成 `diverged`——产物看起来"复核过、结论是分歧
    待人工"，实际一次复核都没发生。想保留多模型交叉评审（更强的独立性），在
    自己的配置档里显式填可访问的模型名。
    """

    enabled: bool = Field(
        default=False,
        description="是否启用结论Delphi复审（默认灰度关闭，批量脚本编程传参显式启用）",
    )
    max_rounds: int = Field(default=2, ge=1, le=5, description="最大评审轮数")
    context_lines: int = Field(default=12, ge=2, le=50, description="证据命中行上下文行数")
    reviewers: list[ReviewerConfig] = Field(
        default_factory=lambda: [
            ReviewerConfig(persona="fact_evidence_auditor"),
            ReviewerConfig(persona="fix_vs_intro_discriminator"),
            ReviewerConfig(persona="severity_scope_adjudicator"),
        ],
        description="评审专家列表（独立会话互不可见，匿名互评；model 空=继承主模型）",
    )


class DelphiReviewConfig(BaseModel):
    """Delphi 式违规复审配置（多专家匿名多轮共识，类似代码走查）。

    初筛（正则）召回高但精确率有限，语义级判定（集合是否跨线程共享、
    拼接目标是否用户输入、语言是否匹配条款）交给独立评审专家复核。

    ⚠️ 默认 `model=""` = 继承 `llm.model`（#80，理由同结论域）：
    写死公司网关的 `local-*` 模型名，换网关后专家调用全部 404、复审静默兜底成
    `diverged`（"复核过、有分歧"与"一次都没复核"在产物里长得一样）。
    """

    enabled: bool = Field(default=False, description="是否启用违规Delphi复审")
    max_rounds: int = Field(default=2, ge=1, le=5, description="最大评审轮数")
    context_lines: int = Field(default=12, ge=2, le=50, description="命中行上下文行数")
    reviewers: list[ReviewerConfig] = Field(
        default_factory=lambda: [
            ReviewerConfig(persona="strict_rule_checker"),
            ReviewerConfig(persona="runtime_behavior_analyst"),
        ],
        description="评审专家列表（独立会话互不可见，匿名互评；model 空=继承主模型）",
    )
    conclusion_review: ConclusionReviewConfig = Field(
        default_factory=ConclusionReviewConfig,
        description="结论域复审配置（review.conclusion_review 段，独立灰度开关）",
    )


class AppConfig(BaseModel):
    api: APIConfig = Field(default_factory=APIConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    clustering: ClusteringConfig = Field(default_factory=ClusteringConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    rules: RulesConfig = Field(default_factory=RulesConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    review: DelphiReviewConfig = Field(default_factory=DelphiReviewConfig)
