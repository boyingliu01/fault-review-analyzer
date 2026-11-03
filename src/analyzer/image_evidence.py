"""图片证据提取模块 - 解析、下载故障单描述中的图片，并用视觉 LLM 读取内容。

背景:
    研发云故障单 API 返回的 comments(描述) 中，图片 URL 有两种形态:
        1. 前端占位符: ${tenantCosEndpoint}/cos-devspace/task/default_add/<uuid>/<file>
        2. 公共图床绝对 URL: https://static.dingtalk.com/media/xxx.png
    之前占位符无法解析、钉钉图床完全不识别，LLM 分析时读不到图片，
    常得出"信息不足/无法定位"的结论。

    `${tenantCosEndpoint}` 的具体域名随部署环境而异，由 `RDEV_COS_ENDPOINT` 配置
    （未配置时取 `API_BASE_URL` 的 origin）；两者都没有时不向任何占位域名发请求。
    本模块把"图片下载 + 视觉读图 + 证据缓存"集成为可复用能力，
    供 AnalysisPipeline 在单起复盘时自动调用。

用法:
    from src.analyzer.image_evidence import ImageEvidenceExtractor
    extractor = ImageEvidenceExtractor()
    evidence = await extractor.get_image_evidence(task_data)  # -> 证据文本 或 ""
"""

from __future__ import annotations

import base64
import ipaddress
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urljoin, urlsplit

from loguru import logger

from src.utils.atomic_io import atomic_write_json

#: 视觉读图模型的兜底值；优先取配置 `llm.vision_model`（环境变量 `VISION_MODEL`）。
DEFAULT_VISION_MODEL = "local-qwen3.8-27b"

#: 单张图片下载上限：截图正常在几 MB 内，超过这个量级说明不是截图（或服务端返回了错误页）。
MAX_IMAGE_BYTES = 20 * 1024 * 1024

#: 允许的非图片 Content-Type：部分对象存储以 octet-stream 返回图片。
_OCTET_STREAM_TYPES = frozenset({"application/octet-stream", "binary/octet-stream"})

#: cos-devspace 图片引用：占位符或已解析的绝对 URL。
#: base 分组用于区分"需要拼接端点"与"可直接访问"。
_COS_REF_RE = re.compile(
    r"(?P<base>\$\{tenantCosEndpoint\}|https?://[^\s)/]+)"
    r"/cos-devspace/task/(?P<task>[^/\s]+)/(?P<uuid>[^/\s]+)/(?P<name>[^)\s]+)"
)

#: markdown 图片语法中的绝对 https URL（钉钉等公共图床），兼容可选 title。
_MD_HTTPS_IMAGE_RE = re.compile(
    r"!\[[^\]]*\]\(\s*(?P<url>https://[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)"
)

#: 落盘扩展名白名单：文件名来自故障单描述，不能把 `.html` 之类当图片后缀写出去。
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"})

_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})

#: 最多跟随的重定向跳数：图片 URL 正常不重定向，超过说明是异常链路。
_MAX_REDIRECTS = 3

# 默认输出目录: <repo>/output/cos_images
_OUT_DIR = Path(__file__).parent.parent.parent / "output" / "cos_images"

# 视觉读图 prompt（结构化 schema，便于机器消费与跨单去重）
_VISION_PROMPT = """你是多模态图像分析专家。请仔细分析这张研发云故障单截图，严格按以下分节输出提取结果。

【图片类型】接口报错截图 / 界面操作截图 / 数据表格 / IM群聊记录 / 设计文档 / 其他

【错误码与报错】图中出现的所有错误码、resultCode、resultMsg、HTTP状态码、异常堆栈（原样照抄，没有则写"无"）

【接口信息】请求方法+URL、请求参数名/值、响应字段/值（原样照抄，没有则写"无"）

【界面要点】页面名称、关键字段值、表单状态、按钮位置、被红框/箭头标注的区域及其含义

【故障线索】基于以上内容，图中体现的与故障原因直接相关的关键信息（1-3条）

要求：只提取图中实际存在的信息，不要编造；错误码和参数必须逐字准确。"""


def extract_image_refs(description: str) -> list[tuple[str, str, str]]:
    """从描述中提取 cos-devspace 的 (taskpath, uuid, filename) 引用列表。

    taskpath 为 cos-devspace/task/ 下的子路径段（如 default_add 或任务号）。
    """
    return [
        (m.group("task"), m.group("uuid"), m.group("name"))
        for m in _COS_REF_RE.finditer(description or "")
    ]


def resolve_url(taskpath: str, uuid: str, filename: str, endpoint: str = "") -> str:
    """把 cos-devspace 引用解析为可访问 URL；端点为空时返回空串。"""
    base = (endpoint or "").strip().rstrip("/")
    if not base:
        return ""
    return f"{base}/cos-devspace/task/{taskpath}/{uuid}/{filename}"


@dataclass(frozen=True)
class _ImageSource:
    """一张待下载图片：URL + 落盘文件名。"""

    url: str
    filename: str


#: inet_aton 兼容的数字/十六进制主机名（2130706433、0x7f000001、127.1）。
_NUMERIC_HOST_RE = re.compile(r"^(?:0[xX][0-9A-Fa-f.]+|[0-9.]+)$")


def _is_disallowed_literal_host(host: str) -> bool:
    """字面量主机名是否指向本机/私网（域名一律放行，不做 DNS 解析）。"""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # 部分 libc 会把这类写法按 inet_aton 解析成 127.0.0.1，ipaddress 却无法
        # 识别；它们不可能是合法公网域名，直接拒绝（不需要 DNS 即可触发的 SSRF）。
        return bool(_NUMERIC_HOST_RE.match(host))
    return any((ip.is_private, ip.is_loopback, ip.is_link_local, ip.is_reserved, ip.is_unspecified))


def _https_url_parts(url: str) -> SplitResult | None:
    """解析 https URL；scheme/主机不合法时返回 None。"""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return parsed


def _is_public_https_url(url: str) -> bool:
    """是否为可安全直接访问的 https URL。

    只拦字面量私网/环回地址（不做 DNS 解析，避免引入解析失败与 DNS rebinding
    复杂度）：钉钉等公共图床是域名，正常的 COS 也是域名；而 `127.0.0.1`、
    `10.x`、`192.168.x` 这类字面量只可能来自异常输入。
    """
    parsed = _https_url_parts(url)
    if parsed is None:
        return False
    if any((parsed.username, parsed.password)):
        return False
    host = parsed.hostname or ""
    return not _is_disallowed_literal_host(host.strip("[]").lower())


def _is_http_url(url: str) -> bool:
    """是否具备 http(s) 下载所需的最小结构。

    只校验 scheme/主机/无 userinfo，不拦私网地址：`RDEV_COS_ENDPOINT` 是运维配置
    （受信输入），内网 http 端点可能是刻意配置；来自故障单描述的 URL 另走
    `_is_public_https_url`。
    """
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    return not any((parsed.username, parsed.password))


def _filename_from_url(url: str) -> str:
    """从 URL 路径取文件名；取不到时给一个稳定的兜底名。"""
    name = Path(urlsplit(url).path).name
    return name or "image"


def _first(*values: str | None) -> str:
    """第一个非空白字符串（去首尾空白）；全空时返回空串（配置优先级用）。"""
    for value in values:
        text = (value or "").strip()
        if text:
            return text
    return ""


def _origin(url: str) -> str:
    """取 URL 的 scheme://host[:port]；无有效 origin 时返回空串。"""
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _cos_source(match: re.Match[str], endpoint: str) -> tuple[_ImageSource | None, bool, bool]:
    """单个 cos 引用 → (图片源, 是否因未配置端点跳过, 是否因 URL 不安全拒绝)。

    绝对 URL 分支来自故障单描述（不可信输入），必须过 `_is_public_https_url`；
    占位符分支的端点是运维配置（受信输入），只校验 URL 结构。
    """
    name = match.group("name")
    if match.group("base") == "${tenantCosEndpoint}":
        url = resolve_url(match.group("task"), match.group("uuid"), name, endpoint)
        return (_ImageSource(url, name), False, False) if url else (None, True, False)
    url = match.group(0)
    if not _is_public_https_url(url):
        logger.warning("[图片证据] 跳过不安全的 cos 图片 URL: {url}", url=url[:120])
        return None, False, True
    return _ImageSource(url, name), False, False


def _collect_cos_sources(
    text: str, endpoint: str
) -> tuple[list[tuple[int, _ImageSource]], int, int]:
    """收集 cos 候选，返回 (候选, 未配置端点跳过数, 不安全 URL 拒绝数)。"""
    candidates: list[tuple[int, _ImageSource]] = []
    skipped = 0
    rejected = 0
    for match in _COS_REF_RE.finditer(text):
        source, skipped_for_endpoint, unsafe = _cos_source(match, endpoint)
        skipped += int(skipped_for_endpoint)
        rejected += int(unsafe)
        if source is not None:
            candidates.append((match.start(), source))
    return candidates, skipped, rejected


def _collect_https_sources(text: str) -> tuple[list[tuple[int, _ImageSource]], int]:
    """收集 markdown 中的公共 https 图片（钉钉图床等），返回 (候选, 拒绝数)。"""
    candidates: list[tuple[int, _ImageSource]] = []
    rejected = 0
    for match in _MD_HTTPS_IMAGE_RE.finditer(text):
        url = match.group("url")
        if "/cos-devspace/task/" in url:
            continue  # 已由 cos 收集器处理，避免同一 URL 被拒绝计数两次
        if not _is_public_https_url(url):
            logger.warning("[图片证据] 跳过不安全的图片 URL: {url}", url=url[:120])
            rejected += 1
            continue
        candidates.append((match.start(), _ImageSource(url, _filename_from_url(url))))
    return candidates, rejected


def _dedupe_sources(candidates: list[tuple[int, _ImageSource]]) -> list[_ImageSource]:
    """按出现顺序去重（同一 URL 只保留第一次出现）。"""
    seen: set[str] = set()
    sources: list[_ImageSource] = []
    for _, source in sorted(candidates, key=lambda item: item[0]):
        if source.url in seen:
            continue
        seen.add(source.url)
        sources.append(source)
    return sources


def _image_sources(description: str, endpoint: str) -> tuple[list[_ImageSource], int, int]:
    """按出现顺序抽取可下载图片，返回 (sources, 未配置端点跳过数, 不安全 URL 拒绝数)。

    - cos-devspace 占位符：用 `endpoint` 拼 URL；端点为空时跳过并计数（不请求假域名）。
    - cos-devspace 绝对 URL：过公网校验后使用（描述里的历史链接不可信）。
    - 其它 markdown 绝对 https 图片：过公网校验后使用（钉钉图床等）。
    同一 URL 只保留第一次出现。
    """
    text = description or ""
    cos_candidates, skipped_cos, rejected_cos = _collect_cos_sources(text, endpoint)
    https_candidates, rejected_https = _collect_https_sources(text)
    candidates = cos_candidates + https_candidates
    return _dedupe_sources(candidates), skipped_cos, rejected_cos + rejected_https


class ImageEvidenceExtractor:
    """下载故障单占位符图片并用视觉 LLM 提取证据文本。

    设计:
        - 缓存: 图片下载到 <out_dir>/<urId>/，读图结果缓存到 image_evidence.json。
          已有缓存则直接复用，不重复下载/读图。
        - 失败降级: 图片下载或视觉读图失败时返回空字符串，不影响主分析流程。
        - 可注入视觉 provider，便于测试。
    """

    def __init__(
        self,
        out_dir: Path | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        vision_model: str | None = None,
        timeout: int = 60,
        cos_endpoint: str | None = None,
    ) -> None:
        """初始化。

        Args:
            out_dir: 图片/证据缓存目录（默认 output/cos_images）。
            api_key: 视觉 LLM API key（默认从配置读取）。
            base_url: 视觉 LLM base_url（默认从配置读取）。
            vision_model: 视觉模型名（默认取 `llm.vision_model` / `VISION_MODEL`）。
            timeout: 下载/读图超时秒数。
            cos_endpoint: `${tenantCosEndpoint}` 的真实地址（默认取
                `api.cos_endpoint` / `RDEV_COS_ENDPOINT`，再回退 `API_BASE_URL` 的 origin）。
        """
        self._out_dir = out_dir or _OUT_DIR
        self._api_key = api_key
        self._base_url = base_url
        self._vision_model = vision_model
        self._timeout = timeout
        self._cos_endpoint = cos_endpoint
        self._runtime_config: tuple[str, str, str, str] | None = None
        self._config_error = ""

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_cos_endpoint(configured: str, base_url: str) -> str:
        """cos 端点：显式配置 > API origin；显式值非法时回退 API origin。"""
        fallback = _origin(base_url)
        endpoint = (_first(configured) or fallback).rstrip("/")
        if endpoint and not _is_http_url(endpoint):
            logger.warning(
                "[图片证据] 图片服务地址结构非法，改用 API origin: {endpoint}", endpoint=endpoint
            )
            return fallback
        return endpoint

    @staticmethod
    def _read_config() -> Any | None:
        """读取配置对象；失败返回 None（读配置失败不应让整单复盘失败）。"""
        from src.config.manager import ConfigManager

        try:
            # validate=False：这里只是取 llm/api 段的几个字段，整套 api 段凭据检查不该由
            # 一个子组件触发——否则"缺 DEVCLOUD_TOKEN"会报在这里，而报错的组件根本不碰
            # 研发云。凭据校验归入口（CLI 走 load_config_or_exit；API 侧尚未接，见 issue #27）。
            return ConfigManager().load(validate=False)
        except Exception as e:  # noqa: BLE001 配置损坏/依赖缺失只让图片证据退化为缺失，不能拖垮复盘
            logger.warning(
                "[图片证据] 读取运行时配置失败，退化为注入值/默认值: {err}",
                err=f"{type(e).__name__}: {e}"[:120],
            )
            return None

    def _config_values(self, config: Any) -> tuple[str, str, str, str]:
        """从配置对象组装 (视觉 api_key, base_url, 视觉模型, cos 端点)。"""
        if config is None:
            return (
                _first(self._api_key),
                _first(self._base_url),
                _first(self._vision_model, DEFAULT_VISION_MODEL),
                self._resolve_cos_endpoint(_first(self._cos_endpoint), _first(self._base_url)),
            )
        return (
            _first(self._api_key, config.llm.api_key),
            _first(self._base_url, config.llm.base_url),
            _first(self._vision_model, config.llm.vision_model, DEFAULT_VISION_MODEL),
            self._resolve_cos_endpoint(
                _first(self._cos_endpoint, config.api.cos_endpoint), config.api.base_url
            ),
        )

    def _load_runtime_config(self) -> tuple[str, str, str, str]:
        """读取 (视觉 api_key, base_url, 视觉模型, cos 端点)，结果按实例缓存。

        一次复盘会为每张图调 `_vision_read`，重复 `ConfigManager.load` 既慢又会把
        同一次配置读取失败放大成 N 条日志；缓存后只在首次读取。
        """
        if self._runtime_config is None:
            config = self._read_config()
            if config is None:
                self._config_error = "读取运行时配置失败，无法确定图片服务地址与视觉模型"
            self._runtime_config = self._config_values(config)
        return self._runtime_config

    # ------------------------------------------------------------------
    # 图片下载
    # ------------------------------------------------------------------
    @staticmethod
    def _content_type_allowed(content_type: str) -> bool:
        """Content-Type 是否可当图片；缺省放行，显式非图片则拒绝。"""
        if not content_type:
            return True
        return content_type.startswith("image/") or content_type in _OCTET_STREAM_TYPES

    @classmethod
    def _response_problem(cls, response: Any) -> str:
        """响应不可作为图片的原因；可用时返回空串。"""
        if response.status_code != 200:
            return f"HTTP {response.status_code}"
        content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
        if cls._content_type_allowed(content_type):
            return ""
        return f"Content-Type={content_type}"

    @staticmethod
    async def _read_body(response: Any, urid: int) -> bytes | None:
        """流式读取响应体；超过大小上限时记日志并返回 None（空响应返回 b""）。"""
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                logger.warning(
                    "[图片证据] {urid} 图片超过大小上限 {limit} 字节，已跳过",
                    urid=urid,
                    limit=MAX_IMAGE_BYTES,
                )
                return None
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _redirect_target(url: str, response: Any, urid: int) -> str:
        """重定向的下一跳；缺失或目标不安全时返回空串。"""
        location = str(response.headers.get("location") or "")
        if not location:
            logger.warning("[图片证据] {urid} 图片重定向缺少 Location", urid=urid)
            return ""
        target = urljoin(url, location)
        if not _is_public_https_url(target):
            logger.warning(
                "[图片证据] {urid} 拒绝重定向到非公网 https 地址: {target}",
                urid=urid,
                target=target[:120],
            )
            return ""
        return target

    async def _fetch_body(self, client: Any, url: str, urid: int) -> bytes | None:
        """请求图片并逐跳跟随重定向，返回响应体（None 表示超限/失败）。

        不能用 `follow_redirects=True`：它只校验第一跳，后续跳去哪都由服务端决定，
        而描述里的 URL 来自故障单（不可信输入）。这里每一跳都重新校验。
        """
        for _ in range(_MAX_REDIRECTS + 1):
            async with client.stream("GET", url) as response:
                if response.status_code in _REDIRECT_CODES:
                    url = self._redirect_target(url, response, urid)
                    if not url:
                        return b""
                    continue
                return await self._stream_body(response, urid)
        logger.warning(
            "[图片证据] {urid} 图片重定向超过 {limit} 跳，已放弃",
            urid=urid,
            limit=_MAX_REDIRECTS,
        )
        return b""

    async def _stream_body(self, response: Any, urid: int) -> bytes | None:
        """校验单次响应并读取响应体；不可用时返回 b""。"""
        problem = self._response_problem(response)
        if problem:
            logger.warning(
                "[图片证据] {urid} 图片下载失败 {problem}",
                urid=urid,
                problem=problem,
            )
            return b""
        body = await self._read_body(response, urid)
        if body == b"":
            logger.warning("[图片证据] {urid} 图片响应体为空", urid=urid)
        return body

    async def _download_one(self, url: str, dest: Path, urid: int) -> bool:
        """下载单张图片到 `dest`；成功写盘返回 True。

        流式读取并限制大小、校验 Content-Type：图片 URL 来自故障单描述，可能是
        任意公网地址，不能把"200 + 任意响应体"都当截图（错误页/超大文件都会浪费
        后续视觉模型的调用）。
        失败只记 WARNING 并返回 False —— 单张图下载失败继续下一张（COS 侧的网络/
        证书/解码异常类型不可枚举，见 `noqa: BLE001`）。
        """
        import httpx

        if not _is_http_url(url):
            logger.warning("[图片证据] {urid} 跳过结构非法的图片 URL", urid=urid)
            return False
        try:
            # 异步下载：避免在事件循环内阻塞，拖慢批量并发分析
            async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=False) as client:
                body = await self._fetch_body(client, url, urid)
            if not body:  # None=超限，b""=空响应/被拒绝；具体原因已在 _fetch_body 内记录
                return False
            dest.write_bytes(body)
            return True
        except Exception as e:  # noqa: BLE001 单张图下载失败继续下一张；COS 侧网络/证书/解码异常类型不可枚举
            logger.warning("[图片证据] {urid} 图片下载异常: {err}", urid=urid, err=str(e)[:80])
        return False

    @staticmethod
    def _image_dest(urid_dir: Path, index: int, fname: str) -> Path:
        """第 `index` 张图的落盘路径（扩展名只保留短字母数字后缀）。"""
        suffix = Path(fname).suffix.lower()
        return urid_dir / f"image_{index}{suffix if suffix in _IMAGE_SUFFIXES else '.img'}"

    @staticmethod
    def _usable(path: Path) -> bool:
        """图片文件是否可用：存在且非空（空文件当作下载失败）。"""
        return path.exists() and path.stat().st_size > 0

    @staticmethod
    def _record_gap(urid: int, reason: str, gap_reasons: list[str] | None) -> None:
        """记日志 + 写入调用方的降级原因（调用方不收集时只记日志）。"""
        logger.warning("[图片证据] {urid} {reason}", urid=urid, reason=reason)
        if gap_reasons is not None and reason not in gap_reasons:
            gap_reasons.append(reason)

    def _note_cos_gap(self, urid: int, skipped: int, gap_reasons: list[str] | None) -> None:
        """未配置端点导致 cos 截图被跳过时，记日志 + 写入调用方的降级原因。"""
        if not skipped:
            return
        self._record_gap(
            urid,
            (
                "未配置图片服务地址（RDEV_COS_ENDPOINT 与 API_BASE_URL 均为空），"
                f"已跳过 {skipped} 张 cos-devspace 截图"
            ),
            gap_reasons,
        )

    def _note_source_gaps(
        self,
        urid: int,
        has_images: bool,
        skipped_cos: int,
        rejected: int,
        gap_reasons: list[str] | None,
    ) -> None:
        """登记"图片还没下载就缺了"的原因（配置失败 / 不安全 URL / 未配置端点）。"""
        if self._config_error and has_images:
            self._record_gap(urid, self._config_error, gap_reasons)
        if rejected:
            self._record_gap(
                urid,
                f"已跳过 {rejected} 张不安全的截图 URL（仅允许公网 https）",
                gap_reasons,
            )
        self._note_cos_gap(urid, skipped_cos, gap_reasons)

    async def _download_sources(
        self,
        urid: int,
        urid_dir: Path,
        sources: list[_ImageSource],
        gap_reasons: list[str] | None = None,
    ) -> list[Path]:
        """逐张下载（断点续传），返回成功落盘的图片路径；失败数写入降级原因。"""
        paths: list[Path] = []
        for i, source in enumerate(sources, 1):
            dest = self._image_dest(urid_dir, i, source.filename)
            if not self._usable(dest):
                await self._download_one(source.url, dest, urid)
            if self._usable(dest):
                paths.append(dest)
        failed = len(sources) - len(paths)
        if failed:
            self._record_gap(
                urid,
                f"{failed}/{len(sources)} 张图片下载失败（网络/HTTP/类型/大小/重定向校验）",
                gap_reasons,
            )
        return paths

    async def download_images(
        self,
        urid: int,
        description: str,
        *,
        gap_reasons: list[str] | None = None,
    ) -> list[Path]:
        """下载单子描述中的图片，返回已存在的图片路径列表（断点续传）。

        图片保存为 <out_dir>/<urid>/image_<i><ext>。
        未配置 cos 端点时，占位符图片会被跳过并把原因写入 `gap_reasons`。
        """
        _, _, _, endpoint = self._load_runtime_config()
        sources, skipped_cos, rejected = _image_sources(description, endpoint)
        has_images = bool(sources or skipped_cos or rejected)
        self._note_source_gaps(urid, has_images, skipped_cos, rejected, gap_reasons)
        if not sources:
            return []
        urid_dir = self._out_dir / str(urid)
        urid_dir.mkdir(parents=True, exist_ok=True)
        return await self._download_sources(urid, urid_dir, sources, gap_reasons)

    # ------------------------------------------------------------------
    # 视觉读图
    # ------------------------------------------------------------------
    @staticmethod
    def _image_data_url(image_path: Path) -> str:
        """图片 → `data:image/<ext>;base64,...`。"""
        b64 = base64.b64encode(image_path.read_bytes()).decode()
        suffix = image_path.suffix.lstrip(".").lower() or "png"
        return f"data:image/{suffix};base64,{b64}"

    @staticmethod
    async def _call_vision(
        api_key: str,
        base_url: str | None,
        model: str,
        data_url: str,
    ) -> str:
        """调视觉模型读一张图，返回文本（无内容时空串）。"""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        try:
            response = await client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _VISION_PROMPT},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                max_tokens=2000,
            )
            return response.choices[0].message.content or ""
        finally:
            await client.close()

    async def _vision_read(self, image_path: Path) -> str:
        """调用视觉 LLM 读取单张图片，返回提取文本。失败返回空串。"""
        try:
            api_key, base_url, vision_model, _ = self._load_runtime_config()
            if not api_key:
                return ""
            data_url = self._image_data_url(image_path)
            return await self._call_vision(api_key, base_url, vision_model, data_url)
        except Exception as e:  # noqa: BLE001 有意覆盖 openai 未安装(ImportError)、网关异常与响应结构异常，读图失败退化为无该图证据
            logger.warning(
                "[图片证据] 视觉读图失败 {path}: {err}", path=image_path.name, err=str(e)[:80]
            )
            return ""

    # ------------------------------------------------------------------
    # 证据组装与缓存
    # ------------------------------------------------------------------
    def _evidence_cache_path(self, urid: int) -> Path:
        return self._out_dir / str(urid) / "image_evidence.json"

    @staticmethod
    def _description_hash(description: str) -> str:
        """描述内容的 hash，用于缓存失效判断（任务单后续补图/改描述时重新提取）。"""
        import hashlib

        return hashlib.sha256((description or "").encode("utf-8")).hexdigest()[:16]

    def _read_evidence_cache(self, urid: int) -> dict[str, Any] | None:
        """读证据缓存文件；不可读或结构非预期都返回 None（并按原因记 WARNING）。

        两种失败都记日志是刻意的：不记会让"这张单没截图"与"缓存坏了"在结果上
        完全不可区分。
        """
        fp = self._evidence_cache_path(urid)
        if not fp.exists():
            return None
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 缓存不可读只影响本单证据补全，降级重提取
            logger.warning(
                "[图片证据] {urid} 证据缓存不可读，按无证据重新提取: {path} ({err})",
                urid=urid,
                path=str(fp),
                err=f"{type(e).__name__}: {e}"[:120],
            )
            return None
        if isinstance(data, dict):
            return data
        # JSON 合法但结构非预期（历史版本/人工改动）：读它会在这里或下游炸掉
        logger.warning(
            "[图片证据] {urid} 证据缓存结构非预期({kind})，忽略并重新提取",
            urid=urid,
            kind=type(data).__name__,
        )
        return None

    def _is_stale(self, urid: int, cached_hash: Any, description_hash: str) -> bool:
        """缓存是否因描述变更而失效（未记录 hash 的历史缓存一律当作有效）。"""
        if not cached_hash or cached_hash == description_hash:
            return False
        logger.info(
            "[图片证据] {urid} 描述已变更({old}→{new})，缓存失效",
            urid=urid,
            old=cached_hash,
            new=description_hash,
        )
        return True

    @staticmethod
    def _evidence_lines(data: dict[str, Any]) -> str:
        """缓存结构 → 证据文本（每张图一行 + 可选综合判断）。"""
        parts = [
            f"[图片 {img.get('image', '')}] {img.get('content', '')}"
            for img in data.get("image_evidence", [])
            if img.get("content", "")
        ]
        rc = data.get("real_root_cause", "")
        if rc:
            parts.append(f"[综合判断] {rc}")
        return "\n".join(parts)

    def _load_cached_evidence(self, urid: int, description_hash: str) -> str:
        """读取已缓存的证据文本；存在且描述未变更则返回，否则空串（触发重提取）。"""
        data = self._read_evidence_cache(urid)
        if data is None:
            return ""
        if self._is_stale(urid, data.get("description_hash", ""), description_hash):
            return ""
        return self._evidence_lines(data)

    def _save_evidence(self, urid: int, payload: dict[str, Any]) -> None:
        # 走原子写：这里是**视觉模型读图结果**的缓存，裸 write_text 被中断会留下半截
        # JSON，下次加载时 json.loads 失败 ⇒ 静默重跑一次付费读图（与 atomic_io 的
        # 立模块动机同源，见 src/utils/atomic_io.py docstring）。
        atomic_write_json(self._evidence_cache_path(urid), payload, indent=2)

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    @staticmethod
    def _task_urid(task_data: dict[str, Any]) -> Any:
        """从任务数据取单号（三种键名兼容）。"""
        return task_data.get("urId") or task_data.get("task_id") or task_data.get("taskId")

    async def _read_images(self, image_paths: list[Path]) -> list[dict[str, str]]:
        """逐张读图，只保留有文字的图。"""
        evidence_list: list[dict[str, str]] = []
        for path in image_paths:
            text = await self._vision_read(path)
            if text:
                evidence_list.append({"image": path.name, "type": "", "content": text, "clue": ""})
        return evidence_list

    @staticmethod
    def _evidence_text(evidence_list: list[dict[str, str]]) -> str:
        """证据条目 → 多行文本。"""
        return "\n".join(f"[图片 {e['image']}] {e['content']}" for e in evidence_list)

    def _evidence_payload(
        self,
        urid: int,
        title: str,
        desc_hash: str,
        evidence_list: list[dict[str, str]],
    ) -> dict[str, Any]:
        """写入缓存的载荷（含描述 hash，供后续失效判断）。"""
        return {
            "urId": urid,
            "title": title,
            "description_hash": desc_hash,
            "image_evidence": evidence_list,
            "real_root_cause": "",
        }

    async def get_image_evidence(
        self,
        task_data: dict[str, Any],
        *,
        gap_reasons: list[str] | None = None,
    ) -> str:
        """获取单起故障的图片证据文本。

        若已有有效缓存（描述未变更）则直接返回；否则下载图片 + 视觉读图 + 缓存。
        无图片或失败时返回空串。

        Args:
            task_data: 任务数据 dict（含 description / title / urId 等）。
            gap_reasons: 可选回写通道；"有图但没读到"的具体原因（如未配置端点）
                会追加到这里，供调用方写进降级清单。

        Returns:
            图片证据文本（多行），无则空串。
        """
        urid = self._task_urid(task_data)
        if urid is None:
            return ""
        description = task_data.get("description", "")
        title = task_data.get("title", "")
        desc_hash = self._description_hash(description)

        # 1. 已有有效缓存 → 直接返回
        cached = self._load_cached_evidence(int(urid), desc_hash)
        if cached:
            return cached

        # 2+N. 无图片 / 下载失败 / 没读到文字 → 都返回空
        image_paths = await self.download_images(int(urid), description, gap_reasons=gap_reasons)
        evidence_list = await self._read_images(image_paths)
        missing = len(image_paths) - len(evidence_list)
        if missing:
            self._record_gap(
                int(urid),
                f"{missing}/{len(image_paths)} 张图片未返回文字证据（视觉读图失败或图片无文字）",
                gap_reasons,
            )
        if not evidence_list:
            return ""

        # 缓存（含描述 hash）
        self._save_evidence(
            int(urid), self._evidence_payload(int(urid), title, desc_hash, evidence_list)
        )
        return self._evidence_text(evidence_list)
