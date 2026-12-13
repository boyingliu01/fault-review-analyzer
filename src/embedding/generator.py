from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import httpx
import numpy as np
from openai import AsyncOpenAI

from src.core.exceptions import EmbeddingError
from src.embedding.models import BatchEmbeddingResult, EmbeddingResult
from src.utils.circuit_breaker import CircuitBreaker, CircuitBreakerError
from src.utils.rate_limiter import AdaptiveRateLimiter

if TYPE_CHECKING:
    from collections.abc import Callable

    from sentence_transformers import SentenceTransformer


class LRUEmbeddingCache:
    """LRU缓存用于存储文本到向量的映射"""

    def __init__(self, max_size: int = 10000, ttl: int = 86400):
        self.max_size = max_size
        self.ttl = ttl
        self._cache: OrderedDict[str, tuple[list[float], datetime]] = OrderedDict()

    def _get_key(self, text: str) -> str:
        """生成文本的缓存键"""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get(self, text: str) -> list[float] | None:
        """获取缓存的向量"""
        key = self._get_key(text)
        if key not in self._cache:
            return None
        vec, timestamp = self._cache[key]
        if datetime.now() - timestamp > timedelta(seconds=self.ttl):
            del self._cache[key]
            return None
        self._cache.move_to_end(key)
        return vec

    def set(self, text: str, vector: list[float]) -> None:
        """设置缓存的向量"""
        key = self._get_key(text)
        if key in self._cache:
            self._cache.move_to_end(key)
        elif len(self._cache) >= self.max_size:
            self._cache.popitem(last=False)
        self._cache[key] = (vector, datetime.now())

    def clear(self) -> None:
        """清空缓存"""
        self._cache.clear()

    def __len__(self) -> int:
        return len(self._cache)


# 会走 AsyncOpenAI 客户端的 provider 白名单（`local` 不在内：它压根不建 client）
_OPENAI_COMPATIBLE_PROVIDERS = frozenset(
    {
        "openai",
        "zhipu",
        "volcengine",
        "example_platform",
        "azure",
        "ollama",
        "vllm",
        "localai",
        "lmstudio",
        "custom-openai",
        "sentence-transformers",
    }
)

# zhipu 的 base_url 写死（不接受配置覆盖），其余 provider 用配置值
_ZHIPU_BASE_URL = "https://open.bigmodel.cn/api/paas/v4/"

# 完全本地、不需要 HTTP 的 provider
_LOCAL_PROVIDERS = frozenset({"local", "sentence-transformers"})


def _hash_vector(text: str, dim: int = 1024) -> list[float]:
    """`local` provider 的确定性向量：SHA256 摘要按位铺开 + L2 归一化。

    单条与批量两条路径共用这一份实现（原先两处是逐字重复的同一段代码）。
    """
    hash_bytes = hashlib.sha256(text.encode()).digest()
    vector = [
        (hash_bytes[i % len(hash_bytes)] + hash_bytes[(i + 1) % len(hash_bytes)] * 0.01) / 255.0
        for i in range(dim)
    ]
    norm = sum(v * v for v in vector) ** 0.5
    if norm > 0:
        vector = [v / norm for v in vector]
    return vector


def _is_volcengine_vision(provider: str, model: str) -> bool:
    """火山视觉 embedding 模型（只能单条走多模态通道）。"""
    return provider == "volcengine" and "vision" in model.lower()


def _ensure_circuit_closed(breaker: CircuitBreaker) -> None:
    """熔断器打开时直接抛出（调用前的守门，不记失败）。"""
    if not breaker.can_execute():
        raise CircuitBreakerError(breaker.name, breaker.reset_timeout)


def _embedding_error(
    prefix: str, exc: Exception, provider: str, model: str, **extra: object
) -> EmbeddingError:
    """把任意异常抹成类型化 `EmbeddingError`（原异常由调用方挂在 `__cause__`）。

    #30：让监控能按 error_code 聚合"向量通道挂了"；#31 已确立"对内不掩蔽"的口径，
    所以只抹类型名，不抹上下文。
    """
    return EmbeddingError(
        f"{prefix}: {type(exc).__name__}",
        context={
            "provider": provider,
            "model": model,
            "exception_type": type(exc).__name__,
            **extra,
        },
    )


def _raise_translated(
    prefix: str,
    exc: Exception,
    breaker: CircuitBreaker,
    limiter: AdaptiveRateLimiter,
    provider: str,
    model: str,
    **extra: object,
) -> None:
    """失败打点后抛出；`ValueError` 原样重抛（"客户端没初始化"不算通道故障）。

    刻意用裸 `raise` 重抛 `ValueError` 本身，而不是 `raise exc from exc`：
    后者会把同一个对象设成自己的 `__cause__`，与改动前的可见异常链不同。
    本函数对调用方恒不返回（标注 None，调用处后面不再接代码）。
    """
    if isinstance(exc, ValueError):
        # Client initialization error - don't record as circuit failure
        raise exc
    breaker.record_failure(exc)
    limiter.record_failure()
    raise _embedding_error(prefix, exc, provider, model, **extra) from exc


def _compact(results: list[list[float] | None]) -> list[list[float]]:
    """去掉占位的 None（正常路径上应全被填满）。"""
    return [r for r in results if r is not None]


def _fill(
    results: list[list[float] | None],
    indices: list[int],
    texts: list[str],
    vectors: list[list[float]],
    store: Callable[[str, list[float]], None],
) -> None:
    """把生成好的向量按原下标落位，并逐条写缓存。"""
    for idx, text, vector in zip(indices, texts, vectors, strict=True):
        results[idx] = vector
        store(text, vector)


def _make_openai_client(provider: str, api_key: str, base_url: str | None) -> AsyncOpenAI | None:
    """按 provider 造 AsyncOpenAI 客户端；不需要 HTTP client 的返回 None。

    `sentence-transformers` 走本地模型（`_init_local_model`），不建连接池——
    见 `_get_client` 里"两条分支各建各的"那段注释。

    `base_url` 允许 None（配置未给时），与改动前直接透传给 `AsyncOpenAI` 的行为一致。
    """
    if provider == "sentence-transformers":
        return None
    url = _ZHIPU_BASE_URL if provider == "zhipu" else base_url
    return AsyncOpenAI(
        api_key=api_key,
        base_url=url,
        http_client=httpx.AsyncClient(trust_env=False, timeout=600.0),
    )


class EmbeddingGenerator:
    def __init__(
        self,
        provider: str = "openai",
        model: str = "text-embedding-3-small",
        api_key: str = "",
        base_url: str | None = None,
        batch_size: int = 100,
        circuit_breaker: CircuitBreaker | None = None,
        timeout: float = 60.0,
        max_concurrency: int = 10,
        enable_cache: bool = True,
        cache_max_size: int = 10000,
        cache_ttl: int = 86400,
    ):
        self.provider = provider
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.batch_size = batch_size
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self._client: AsyncOpenAI | None = None
        self._circuit_breaker = circuit_breaker or CircuitBreaker(
            name=f"embedding_{provider}",
            failure_threshold=5,
            reset_timeout=60.0,
        )
        self._dimension_map = {
            "text-embedding-3-small": 1536,
            "text-embedding-3-large": 3072,
            "text-embedding-ada-002": 1536,
            "embedding-3": 1024,
            "doubao-embedding-large": 4096,
            "doubao-embedding-text-240715": 1024,
            "Doubao-embedding-240715": 1024,
            "doubao-embedding-vision-251215": 2048,
            "all-MiniLM-L6-v2": 384,
            "all-mpnet-base-v2": 768,
            "bge-large-zh-v1.5": 1024,
            "text2vec-large-chinese": 1024,
            "qwen3-embedding-8b": 4096,
            "local-bge-m3": 1024,
            "local-qwen3-embedding-8b": 4096,
            "g-qwen3-embedding-8b": 4096,
        }
        self._local_model: SentenceTransformer | None = None
        # 缓存
        self._cache = (
            LRUEmbeddingCache(max_size=cache_max_size, ttl=cache_ttl) if enable_cache else None
        )
        # 速率限制器
        self._rate_limiter = AdaptiveRateLimiter()
        # 信号量用于并发控制
        self._semaphore = asyncio.Semaphore(max_concurrency)

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        """Get the circuit breaker instance."""
        return self._circuit_breaker

    def _is_openai_compatible(self) -> bool:
        """该 provider 是否走 OpenAI 兼容的 HTTP 客户端。

        **白名单之外还有一条判据**：给了 `base_url` 且不属于本地模型通道
        （`_LOCAL_PROVIDERS`，那些根本不发 HTTP）。理由是"base_url 本身就是声明
        '那里有一个 OpenAI 兼容端点'"，比枚举 provider 名更可靠——
        枚举表要求用户先把自家网关的名字加进源码，等于把配置问题变成改代码问题。
        """
        if self.provider in _OPENAI_COMPATIBLE_PROVIDERS:
            return True
        return bool(self.base_url) and self.provider not in _LOCAL_PROVIDERS

    def _get_client(self) -> AsyncOpenAI | None:
        if self._client is None and self._is_openai_compatible():
            # 显式注入 trust_env=False 的 httpx client（与 LLMProvider 同因）：
            # AsyncOpenAI 在未传 http_client= 时会自建一个 trust_env=True 的 client，
            # 进而解析环境代理变量。畸形 NO_PROXY token（如 "[::1]"）会被
            # httpx._utils.get_environment_proxies() 展开成非法 URL 模式，使构造期直接抛
            # httpx.InvalidURL: Invalid port: ':1]'（实测：畸形 NO_PROXY 下裸
            # AsyncOpenAI() 复现，注入本 client 后正常）。企业网络中亦避免系统代理
            # 干扰内网域名（同 APIClient）。
            #
            # ⚠️ 两条分支**各建各的**，不要提到 if 之外共用：`sentence-transformers`
            # 分支根本不用 HTTP client（见下），共用会让它凭空多出一个永不关闭的
            # 连接池（`AsyncOpenAI.close()` 只管自己持有的那个）。
            self._client = _make_openai_client(self.provider, self.api_key, self.base_url)
        return self._client

    async def close(self) -> None:
        """Close the owned OpenAI client, if it was initialized."""
        if self._client is not None:
            await self._client.close()
            self._client = None

    def _cached(self, text: str) -> list[float] | None:
        """读缓存；未启用缓存或未命中都返回 None。"""
        if self._cache is None:
            return None
        return self._cache.get(text)

    def _store(self, text: str, vector: list[float]) -> None:
        """写缓存（未启用缓存时是 no-op）。"""
        if self._cache is not None:
            self._cache.set(text, vector)

    async def embed_text(self, text: str) -> list[float]:
        cached = self._cache_hit_or_validate(text)
        if cached is not None:
            return cached

        if self.provider in _LOCAL_PROVIDERS:
            return self._store_and_return(text, self._local_embed_single(text))

        _ensure_circuit_closed(self._circuit_breaker)
        try:
            result = await self._guarded_single_call(text)
        except Exception as e:
            _raise_translated(
                "向量化失败",
                e,
                self._circuit_breaker,
                self._rate_limiter,
                self.provider,
                self.model,
            )
        return self._store_and_return(text, result)

    def _cache_hit_or_validate(self, text: str) -> list[float] | None:
        """空文本先抛 ValueError；否则返回缓存命中值或 None（未命中）。"""
        if not text or not text.strip():
            raise ValueError("Text cannot be empty for embedding")
        return self._cached(text)

    def _store_and_return(self, text: str, vector: list[float]) -> list[float]:
        """写缓存后返回向量（两条成功路径共用，避免各写一遍 `_store`）。"""
        self._store(text, vector)
        return vector

    async def _guarded_single_call(self, text: str) -> list[float]:
        """限流 + 并发信号量 + 成功计数打点包住一次单条远程调用。"""
        await self._rate_limiter.acquire()
        async with self._semaphore:
            result = await self._single_remote_call(text)
        self._circuit_breaker.record_success()
        self._rate_limiter.record_success()
        return result

    async def _single_remote_call(self, text: str) -> list[float]:
        """单条远程向量化的分派（火山视觉模型 vs 通用 OpenAI 兼容 /embeddings）。"""
        if _is_volcengine_vision(self.provider, self.model):
            return await self._embed_volcengine_vision(text)
        client = self._get_client()
        if client is None:
            raise ValueError("Embedding client not initialized")
        response = await client.embeddings.create(
            model=self.model,
            input=text,
            timeout=self.timeout,
        )
        return list(response.data[0].embedding)

    async def _embed_volcengine_vision(self, text: str) -> list[float]:
        base_url = (self.base_url or "").rstrip("/")
        if not base_url.endswith("/embeddings/multimodal"):
            if base_url.endswith("/embeddings"):
                base_url = base_url + "/multimodal"
            else:
                base_url = base_url + "/embeddings/multimodal"

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        payload = {
            "model": self.model,
            "input": [{"type": "text", "text": text}],
        }

        # trust_env=False 同 _get_client()：裸构造同样会在构造期解析环境代理变量并被
        # 畸形 NO_PROXY token 打死（实测 bare httpx.AsyncClient() -> InvalidURL）。
        # timeout= 显式给到 client 级：原代码只在请求级传 timeout=30，连接建立阶段仍吃
        # httpx 默认的 5s，与"仅文本 embedding 走这条多模态通道"的长尾延迟不匹配。
        async with httpx.AsyncClient(trust_env=False, timeout=60.0) as client:
            response = await client.post(base_url, json=payload, headers=headers, timeout=30)
            if response.status_code != 200:
                raise Exception(f"HTTP {response.status_code}: {response.text}")
            data = response.json()
            return list(data["data"]["embedding"])

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        results, uncached_indices, uncached_texts = self._split_cached(texts)

        if not uncached_texts:
            # 所有都在缓存中
            return _compact(results)

        await self._embed_uncached(results, uncached_indices, uncached_texts)
        return _compact(results)

    def _split_cached(
        self, texts: list[str]
    ) -> tuple[list[list[float] | None], list[int], list[str]]:
        """按"空文本 / 命中缓存 / 未命中"三分类。

        空文本填零向量（与 `embed_text` 抛 ValueError 不同，这是批量路径的既有约定），
        命中缓存的直接落位，其余返回给调用方去远程生成。
        """
        zero = [0.0] * self.get_dimension()
        results: list[list[float] | None] = [None] * len(texts)
        uncached_indices: list[int] = []
        uncached_texts: list[str] = []
        for i, text in enumerate(texts):
            if not text or not text.strip():
                results[i] = zero
                continue
            cached = self._cached(text)
            if cached is not None:
                results[i] = cached
                continue
            uncached_indices.append(i)
            uncached_texts.append(text)
        return results, uncached_indices, uncached_texts

    async def _embed_uncached(
        self,
        results: list[list[float] | None],
        uncached_indices: list[int],
        uncached_texts: list[str],
    ) -> None:
        """把未命中的文本按 provider 通道生成，原地填进 results 并写缓存。"""
        if self.provider in _LOCAL_PROVIDERS:
            vectors = self._local_embed_batch(uncached_texts)
        elif _is_volcengine_vision(self.provider, self.model):
            # 火山视觉模型只能单条走（复用 embed_text，已含缓存逻辑）
            return await self._fill_one_by_one(results, uncached_indices, uncached_texts)
        else:
            _ensure_circuit_closed(self._circuit_breaker)
            vectors = await self._embed_batch_concurrent(uncached_texts)
        _fill(results, uncached_indices, uncached_texts, vectors, self._store)

    async def _fill_one_by_one(
        self,
        results: list[list[float] | None],
        uncached_indices: list[int],
        uncached_texts: list[str],
    ) -> None:
        """逐条调用 `embed_text`（火山视觉模型）/ 兜底路径。"""
        for idx, text in zip(uncached_indices, uncached_texts, strict=True):
            results[idx] = await self.embed_text(text)

    async def _embed_batch_concurrent(self, texts: list[str]) -> list[list[float]]:
        """并发批量处理embedding"""
        results: list[list[float]] = []

        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            batch_result = await self._embed_batch_internal(batch)
            results.extend(batch_result)

        return results

    def _init_local_model(self) -> SentenceTransformer:
        """Lazy-load the sentence-transformers model (first call only)."""
        if self._local_model is None:
            from src.utils.optional_deps import import_optional

            ST = import_optional(
                "sentence_transformers", feature="本地向量通道"
            ).SentenceTransformer

            self._local_model = ST(self.model)
        return self._local_model

    def _local_embed_single(self, text: str) -> list[float]:
        if self.provider == "sentence-transformers":
            model = self._init_local_model()
            emb = model.encode(text, normalize_embeddings=True)
            return [float(x) for x in emb.tolist()]
        return _hash_vector(text)

    def _local_embed_batch(self, texts: list[str]) -> list[list[float]]:
        if self.provider == "sentence-transformers":
            model = self._init_local_model()
            embs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
            return [e.tolist() for e in embs]
        return [_hash_vector(text) for text in texts]

    async def _embed_batch_internal(self, texts: list[str]) -> list[list[float]]:
        client = self._get_client()
        if client is None:
            raise EmbeddingError(
                "向量化客户端未初始化",
                error_code="EMBED_001",
                context={"provider": self.provider, "model": self.model},
            )

        try:
            response = await client.embeddings.create(
                model=self.model,
                input=texts,
            )

            embeddings = [list(item.embedding) for item in response.data]
            self._circuit_breaker.record_success()
            return embeddings
        except ValueError:
            # Client initialization error - don't record as circuit failure
            raise
        except Exception as e:
            self._circuit_breaker.record_failure(e)
            # #30：与 embed_text 同一口径（类型化 + 保留 __cause__）。
            raise _embedding_error(
                "批量向量化失败", e, self.provider, self.model, batch_size=len(texts)
            ) from e

    async def embed_tasks(
        self,
        task_data: list[dict],
        text_field: str = "combined_text",
    ) -> BatchEmbeddingResult:
        texts = [task.get(text_field, "") for task in task_data]
        embeddings = await self.embed_batch(texts)

        results = []
        for i, (task, embedding) in enumerate(zip(task_data, embeddings, strict=False)):
            results.append(
                EmbeddingResult(
                    task_id=task.get("task_id", i),
                    embedding=embedding,
                    model=self.model,
                    metadata={"text_length": len(task.get(text_field, ""))},
                )
            )

        return BatchEmbeddingResult(
            results=results,
            total_count=len(task_data),
            success_count=len(results),
            error_count=0,
            model=self.model,
        )

    def get_dimension(self) -> int:
        if self.provider == "sentence-transformers" and self._local_model is not None:
            return self._local_model.get_sentence_embedding_dimension() or 384
        return self._dimension_map.get(self.model, 1536)

    @staticmethod
    def cosine_similarity(vec1: np.ndarray, vec2: np.ndarray) -> float:
        dot_product = np.dot(vec1, vec2)
        norm1 = np.linalg.norm(vec1)
        norm2 = np.linalg.norm(vec2)

        if norm1 == 0 or norm2 == 0:
            return 0.0

        return float(dot_product / (norm1 * norm2))

    @staticmethod
    def cosine_similarity_matrix(embeddings: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        normalized = embeddings / (norms + 1e-10)
        result = np.dot(normalized, normalized.T)
        return np.asarray(result)
