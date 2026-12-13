"""图片证据提取模块 - 把故障单描述里的图片 URL 解析、下载，并用视觉 LLM 读取内容。

背景:
    内部平台故障单 API 返回的 comments(描述) 中，图片有两种形态：
    1. 前端占位符：`${tenantCosEndpoint}/cos-devspace/task/default_add/<uuid>/<file>`
       —— 端点由 `api.cos_endpoint`（`RDEV_COS_ENDPOINT`）给出，空则回退
       `API_BASE_URL` 的 origin；两者都空时**不发请求**并登记"未配置图片服务地址"。
    2. 任意 https markdown 图片（如 `static.dingtalk.com` 图床）—— 原样下载。
    之前占位符被拼到一个不存在的示例域名、钉钉图床完全不识别，读图链路 22/22 全失败，
    LLM 分析时读不到图片，常得出"信息不足/无法定位"的结论。

    视觉模型由 `llm.vision_model`（`VISION_MODEL`）指定，空则用 `DEFAULT_VISION_MODEL`。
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
from urllib.parse import urlsplit

from loguru import logger

from src.utils.atomic_io import atomic_write_json

#: 视觉读图默认模型（`llm.vision_model` 为空时用它）。自检的席位枚举
#: （`src/analyzer/model_seats.py`）也读这个常量，两处写两个模型名会让"自检查的
#: 席位"与"读图实际用的席位"对不上。
DEFAULT_VISION_MODEL = "local-qwen3.8-27b"

#: 单张图片下载上限（10 MiB）。截图远小于此；超限按下载失败处理，避免异常大的
#: 响应拖垮内存或塞满缓存目录（#83 的基本防护）。
MAX_IMAGE_BYTES = 10 * 1024 * 1024

#: 未配置 COS 端点时的降级文案（#83 验收口径：产物必须写"未配置图片服务地址"，
#: 而不是把 DNS/网络错误报成"读图失败"）。
COS_ENDPOINT_UNCONFIGURED_REASON = (
    "未配置图片服务地址（RDEV_COS_ENDPOINT 与 API_BASE_URL 均为空），COS 截图未下载"
)

# 匹配占位符(${tenantCosEndpoint})或已解析的 cos-devspace 图片引用
# 捕获 (taskpath, uuid, filename)，支持 task/default_add/... 或 task/<id>/... 路径
_PLACEHOLDER_RE = re.compile(
    r"(?:\$\{tenantCosEndpoint\}|/cos-devspace)"
    r"/task/([^/\s]+)/([^/\s]+)/([^)\s]+)"
)
#: 仅匹配 `${tenantCosEndpoint}` 形态（用于解析出绝对 URL）
_PLACEHOLDER_PATH_RE = re.compile(
    r"\$\{tenantCosEndpoint\}/cos-devspace/task/([^/\s)]+)/([^/\s)]+)/([^)\s]+)"
)
#: markdown 图片语法里的 URL：`![alt](https://...)`，容忍尖括号包裹
_MARKDOWN_URL_RE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?\s*\)")
_ACCEPTED_SCHEMES = ("http", "https")
_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain"})
# 默认输出目录: <repo>/output/cos_images
_OUT_DIR = Path(__file__).parent.parent.parent / "output" / "cos_images"

# 视觉读图 prompt（结构化 schema，便于机器消费与跨单去重）
_VISION_PROMPT = """你是多模态图像分析专家。请仔细分析这张内部平台故障单截图，严格按以下分节输出提取结果。

【图片类型】接口报错截图 / 界面操作截图 / 数据表格 / IM群聊记录 / 设计文档 / 其他

【错误码与报错】图中出现的所有错误码、resultCode、resultMsg、HTTP状态码、异常堆栈（原样照抄，没有则写"无"）

【接口信息】请求方法+URL、请求参数名/值、响应字段/值（原样照抄，没有则写"无"）

【界面要点】页面名称、关键字段值、表单状态、按钮位置、被红框/箭头标注的区域及其含义

【故障线索】基于以上内容，图中体现的与故障原因直接相关的关键信息（1-3条）

要求：只提取图中实际存在的信息，不要编造；错误码和参数必须逐字准确。"""


def extract_image_refs(description: str) -> list[tuple[str, str, str]]:
    """从描述中提取 (taskpath, uuid, filename) 的 cos-devspace 图片引用列表。

    taskpath 为 cos-devspace/task/ 下的子路径段（如 default_add 或任务号）。
    **只认 cos-devspace 路径**（占位符或已解析 URL 均可）；钉钉等任意 https 图床
    由 `extract_image_urls` 统一抽取。
    """
    return [(tp, uuid, fname) for tp, uuid, fname in _PLACEHOLDER_RE.findall(description or "")]


def resolve_url(taskpath: str, uuid: str, filename: str, endpoint: str) -> str:
    """把 cos-devspace 图片引用拼成真实可访问 URL（端点由调用方解析后传入）。"""
    return f"{endpoint.rstrip('/')}/cos-devspace/task/{taskpath}/{uuid}/{filename}"


def url_origin(url: str | None) -> str | None:
    """取 `scheme://host[:port]`；不是合法 http(s) URL 时返回 None。"""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in _ACCEPTED_SCHEMES or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def resolve_cos_endpoint(cos_endpoint: str | None, api_base_url: str | None) -> str | None:
    """COS 端点解析：#83 的唯一口径。

    显式配置优先，其次 `api.base_url` 的 origin；两者都没有返回 None——
    调用方据此**不发请求**并登记"未配置图片服务地址"降级。
    """
    explicit = (cos_endpoint or "").strip()
    if explicit:
        return explicit.rstrip("/")
    return url_origin(api_base_url)


def resolve_vision_model(explicit: str | None, configured: str | None) -> str:
    """读图模型解析：显式注入 > `llm.vision_model` > 内置默认。"""
    return (explicit or "").strip() or (configured or "").strip() or DEFAULT_VISION_MODEL


#: IP 字面量的拒绝类别；顺序无关，任一为真即拒绝。
_PRIVATE_IP_FLAGS = (
    "is_loopback",
    "is_private",
    "is_link_local",
    "is_reserved",
    "is_unspecified",
)


def _literal_ip_rejection(host: str) -> str | None:
    """主机名是 IP 字面量时按类别拒绝；不是字面量（域名）返回 None。"""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if any(getattr(ip, flag) for flag in _PRIVATE_IP_FLAGS):
        return "拒绝环回/私网字面量地址"
    return None


def _host_rejection(host: str) -> str | None:
    """主机名层面的拒绝：空/本机名/IP 字面量；放行返回 None。"""
    if not host:
        return "缺少主机名"
    if host in _LOCAL_HOSTNAMES:
        return "拒绝本机地址"
    return _literal_ip_rejection(host)


def url_rejection_reason(url: str) -> str | None:
    """图片下载的基本防护（#83）：仅 https、拒绝环回/私网字面量。允许时返回 None。

    只拦**字面量**地址（`127.0.0.1`、`10.x`、`[::1]` 等），不做 DNS 解析：
    解析结果随环境漂移，拿它当判据会造出依赖宿主网络的假门禁。域名解析到私网
    属于部署侧问题（企业内网图床本来就可能解析到私网），不在本函数拦截范围。
    """
    parts = urlsplit(url)
    if parts.scheme != "https":
        return f"仅支持 https（实际 {parts.scheme or '无 scheme'}）"
    return _host_rejection((parts.hostname or "").lower())


#: 图床根地址在 markdown 与裸占位符里的写法；后跟 `/cos-devspace/...` 相对路径。
_COS_TOKEN = "${tenantCosEndpoint}"


def _resolve_markdown_url(raw: str, endpoint: str) -> str | None:
    """markdown 里的一条 URL → 可下载地址；不支持的形态返回 None。

    `${tenantCosEndpoint}` 形态要拼上端点；端点未配置时也返回 None，
    由调用方按"COS 引用"计 skipped（与"不支持的形态"区分开）。
    """
    if raw.startswith(_COS_TOKEN):
        return f"{endpoint}{raw[len(_COS_TOKEN) :]}" if endpoint else None
    if raw.startswith(("http://", "https://")):
        return raw
    return None


def _inside(spans: list[tuple[int, int]], pos: int) -> bool:
    """`pos` 是否落在任一区间内（用于跳过 markdown 里已处理过的占位符）。"""
    return any(start <= pos < end for start, end in spans)


def _markdown_entries(
    text: str, endpoint: str
) -> tuple[list[tuple[int, str]], list[tuple[int, int]], int]:
    """markdown 图片：返回 (可下载条目, 各匹配区间, 因端点缺失跳过的数)。"""
    entries: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    skipped = 0
    for match in _MARKDOWN_URL_RE.finditer(text):
        spans.append(match.span())
        raw = match.group(1)
        resolved = _resolve_markdown_url(raw, endpoint)
        if resolved:
            entries.append((match.start(), resolved))
        elif raw.startswith(_COS_TOKEN):
            skipped += 1
    return entries, spans, skipped


def _placeholder_entries(
    text: str, endpoint: str, markdown_spans: list[tuple[int, int]]
) -> tuple[list[tuple[int, str]], int]:
    """markdown 之外的裸占位符：返回 (可下载条目, 因端点缺失跳过的数)。"""
    entries: list[tuple[int, str]] = []
    skipped = 0
    for match in _PLACEHOLDER_PATH_RE.finditer(text):
        if _inside(markdown_spans, match.start()):
            continue
        if not endpoint:
            skipped += 1
            continue
        taskpath, uuid, fname = match.groups()
        entries.append((match.start(), resolve_url(taskpath, uuid, fname, endpoint)))
    return entries, skipped


def _dedup_in_order(entries: list[tuple[int, str]]) -> list[str]:
    """按出现位置排序并去重（同图多个引用只下载一次）。"""
    urls: list[str] = []
    for _pos, url in sorted(entries):
        if url not in urls:
            urls.append(url)
    return urls


def extract_image_urls(description: str, *, cos_endpoint: str | None) -> tuple[list[str], int]:
    """按出现顺序抽取去重后的图片 URL（#83）。

    两类来源统一处理：
    - markdown 图片 `![alt](url)`：绝对 URL 原样保留，`${tenantCosEndpoint}`
      形态按 `cos_endpoint` 解析；
    - 不在 markdown 里的裸占位符 `${tenantCosEndpoint}/cos-devspace/...` 同样解析。

    返回 `(urls, skipped_cos)`：`skipped_cos` 是因端点未配置而跳过的 COS 引用数，
    由调用方登记降级——否则"这单没截图"与"没配图片地址"在产物里完全同形。
    """
    endpoint = (cos_endpoint or "").strip().rstrip("/")
    text = description or ""
    entries, spans, skipped_md = _markdown_entries(text, endpoint)
    extra, skipped_ph = _placeholder_entries(text, endpoint, spans)
    return _dedup_in_order(entries + extra), skipped_md + skipped_ph


class ImageServiceNotConfigured(Exception):
    """COS 端点未配置，相关截图没有被下载（#83）。

    `partial_text` 是同时可用的其他来源证据（如钉钉图床），`skipped_refs` 是被跳过的
    COS 引用数。之所以用异常而不是只返回空串：调用方**必须**把这件事登记进产物降级
    清单，否则"没截图"与"没配图片地址"在产物里同形（#32 的口径）。
    """

    def __init__(self, skipped_refs: int, partial_text: str = "") -> None:
        self.skipped_refs = skipped_refs
        self.partial_text = partial_text
        self.reason = f"{COS_ENDPOINT_UNCONFIGURED_REASON}（跳过 {skipped_refs} 张）"
        super().__init__(self.reason)


@dataclass(frozen=True)
class DownloadOutcome:
    """一次下载批次的结果：可用图片路径 + 因端点未配置而跳过的 COS 引用数。"""

    paths: tuple[Path, ...] = ()
    skipped_cos: int = 0


@dataclass(frozen=True)
class ImageEvidenceOutcome:
    """一次图片证据提取的结果：证据文本 + 被跳过的 COS 引用数。"""

    text: str = ""
    skipped_cos: int = 0


class ImageEvidenceExtractor:
    """下载故障单图片并用视觉 LLM 提取证据文本。

    设计:
        - 缓存: 图片下载到 <out_dir>/<urId>/，读图结果缓存到 image_evidence.json。
          已有缓存则直接复用，不重复下载/读图。
        - 失败降级: 图片下载或视觉读图失败时返回空字符串，不影响主分析流程。
        - 可注入视觉 provider 与 COS 端点，便于测试。
    """

    def __init__(
        self,
        out_dir: Path | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        vision_model: str = "",
        timeout: int = 60,
        cos_endpoint: str | None = None,
    ) -> None:
        """初始化。

        Args:
            out_dir: 图片/证据缓存目录（默认 output/cos_images）。
            api_key: 视觉 LLM API key（默认从配置读取）。
            base_url: 视觉 LLM base_url（默认从配置读取）。
            vision_model: 视觉模型名（空 = 取 `llm.vision_model`，再空则内置默认）。
            timeout: 下载/读图超时秒数。
            cos_endpoint: 图片服务端点。None = 从配置解析（`api.cos_endpoint` →
                `api.base_url` origin）；显式传 `""` 表示"已知未配置"，不查配置。
        """
        self._out_dir = out_dir or _OUT_DIR
        self._api_key = api_key
        self._base_url = base_url
        self._vision_model = vision_model
        self._timeout = timeout
        self._cos_endpoint_override = cos_endpoint

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _load_llm_config(self) -> tuple[str, str, str]:
        """从 ConfigManager 读取 LLM 配置（视觉模型走同一 example_platform 代理）。"""
        if self._api_key and self._base_url:
            return self._api_key, self._base_url, resolve_vision_model(self._vision_model, "")
        from src.config.manager import ConfigManager

        # validate=False：这里只是取 llm 段的字段，整套 api 段凭据检查不该由
        # 一个子组件触发——否则"缺 DEVCLOUD_ACCESS_TOKEN"会报在这里，而报错的组件根本不碰
        # 内部平台。凭据校验归入口（CLI 走 load_config_or_exit；API 侧见 #27）。
        config = ConfigManager().load(validate=False).llm
        model = resolve_vision_model(self._vision_model, config.vision_model)
        return config.api_key, config.base_url, model

    def _cos_endpoint(self) -> str | None:
        """图片服务端点：显式注入优先，否则按配置解析（#83）。"""
        if self._cos_endpoint_override is not None:
            return self._cos_endpoint_override.strip().rstrip("/") or None
        from src.config.manager import ConfigManager

        api = ConfigManager().load(validate=False).api
        return resolve_cos_endpoint(api.cos_endpoint, api.base_url)

    # ------------------------------------------------------------------
    # 图片下载
    # ------------------------------------------------------------------
    async def _download_one(self, url: str, dest: Path, urid: int) -> bool:
        """下载单张图片到 `dest`；成功写盘返回 True。

        失败只记 WARNING 并返回 False —— 单张图下载失败继续下一张（网络/证书/解码
        异常类型不可枚举，见 `noqa: BLE001`）。下载前过 `url_rejection_reason`
        的基本防护（仅 https、拒绝环回/私网字面量），响应体受 `MAX_IMAGE_BYTES` 限制。
        """
        rejected = url_rejection_reason(url)
        if rejected:
            logger.warning(
                "[图片证据] {urid} 跳过图片（{reason}）: {url}",
                urid=urid,
                reason=rejected,
                url=url[:120],
            )
            return False

        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            body = await self._fetch_image(url, urid)
            if body is None:
                return False
            tmp.write_bytes(body)
            tmp.replace(dest)
            return True
        except Exception as e:  # noqa: BLE001 单张图下载失败继续下一张；网络/证书/解码异常类型不可枚举
            logger.warning("[图片证据] {urid} 图片下载异常: {err}", urid=urid, err=str(e)[:80])
        finally:
            tmp.unlink(missing_ok=True)
        return False

    async def _fetch_image(self, url: str, urid: int) -> bytes | None:
        """GET 一张图并按状态码/重定向目标/Content-Type/体积逐项校验；不合格返回 None。"""
        import httpx

        # 异步下载：避免在事件循环内阻塞，拖慢批量并发分析。
        # ⚠️ `trust_env=True` 是本模块的**有意豁免**（AGENTS.md 记录）：COS 与
        # 钉钉图床都要经企业出口代理才能访问，改成 False 会断开走代理的部署
        # ——属需单独立项评估的行为变更，不要顺手改。
        async with (
            httpx.AsyncClient(
                timeout=self._timeout, follow_redirects=True, trust_env=True
            ) as client,
            client.stream("GET", url) as response,
        ):
            if self._reject_status(urid, response.status_code):
                return None
            if self._reject_target(urid, str(response.url)):
                return None
            if self._reject_content_type(urid, response.headers.get("content-type", "")):
                return None
            return await self._read_capped(urid, response)

    @staticmethod
    def _reject_status(urid: int, status: int) -> bool:
        if status == 200:
            return False
        logger.warning("[图片证据] {urid} 图片下载失败 HTTP {status}", urid=urid, status=status)
        return True

    @staticmethod
    def _reject_target(urid: int, target: str) -> bool:
        reason = url_rejection_reason(target)
        if not reason:
            return False
        logger.warning("[图片证据] {urid} 跳过重定向目标（{reason}）", urid=urid, reason=reason)
        return True

    @staticmethod
    def _reject_content_type(urid: int, raw_type: str) -> bool:
        content_type = raw_type.lower()
        if content_type.split(";")[0].strip().startswith("image/"):
            return False
        logger.warning(
            "[图片证据] {urid} 响应不是图片（Content-Type: {ctype}）",
            urid=urid,
            ctype=content_type[:60] or "缺失",
        )
        return True

    @staticmethod
    async def _read_capped(urid: int, response: Any) -> bytes | None:
        """读完响应体；超过 `MAX_IMAGE_BYTES` 或为空都按失败处理。"""
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                logger.warning(
                    "[图片证据] {urid} 图片超过 {limit} 字节上限，丢弃",
                    urid=urid,
                    limit=MAX_IMAGE_BYTES,
                )
                return None
            chunks.append(chunk)
        body = b"".join(chunks)
        return body or None

    @staticmethod
    def _image_dest(urid_dir: Path, index: int, fname: str) -> Path:
        """第 `index` 张图的落盘路径（扩展名取自 URL 路径，清洗成安全后缀）。"""
        suffix = Path(fname).suffix
        safe = "".join(ch for ch in suffix if ch.isalnum() or ch == ".")
        return urid_dir / f"image_{index}{safe or '.img'}"

    @staticmethod
    def _usable(path: Path) -> bool:
        """图片文件是否可用：存在且非空（空文件当作下载失败）。"""
        return path.exists() and path.stat().st_size > 0

    async def download_images(self, urid: int, description: str) -> DownloadOutcome:
        """下载单子里全部图片（cos-devspace + 任意 https 图床），断点续传。

        图片保存为 <out_dir>/<urid>/image_<i><ext>；`skipped_cos` 回传因端点未配置
        被跳过的 COS 引用数，供上层登记降级。
        """
        urls, skipped_cos = extract_image_urls(description, cos_endpoint=self._cos_endpoint())
        if not urls:
            return DownloadOutcome(skipped_cos=skipped_cos)

        urid_dir = self._out_dir / str(urid)
        urid_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []

        for i, url in enumerate(urls, 1):
            dest = self._image_dest(urid_dir, i, urlsplit(url).path)
            # 断点续传：已存在且非空则跳过下载
            if not self._usable(dest):
                await self._download_one(url, dest, urid)
            if self._usable(dest):
                paths.append(dest)
        return DownloadOutcome(tuple(paths), skipped_cos)

    # ------------------------------------------------------------------
    # 视觉读图
    # ------------------------------------------------------------------
    @staticmethod
    def _image_data_url(image_path: Path) -> str:
        """图片 → `data:image/<ext>;base64,...`。"""
        b64 = base64.b64encode(image_path.read_bytes()).decode()
        suffix = image_path.suffix.lstrip(".").lower() or "png"
        return f"data:image/{suffix};base64,{b64}"

    async def _call_vision(
        self,
        api_key: str,
        base_url: str | None,
        model: str,
        data_url: str,
    ) -> str:
        """调视觉模型读一张图，返回文本（无内容时空串）。"""
        import httpx
        from openai import AsyncOpenAI

        # 显式给出代理来源（AGENTS.md 的 httpx 口径，与 llm_provider 同判据）：
        # 不传 http_client 时 SDK 会自建 trust_env=True 的 client，宿主的畸形
        # NO_PROXY 会让它在**构造期**就抛 InvalidURL，读图直接全灭。
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            http_client=httpx.AsyncClient(trust_env=False, timeout=float(self._timeout)),
        )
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
            api_key, base_url, model = self._load_llm_config()
            if not api_key:
                return ""
            data_url = self._image_data_url(image_path)
            return await self._call_vision(api_key, base_url, model, data_url)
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

    async def collect_image_evidence(self, task_data: dict[str, Any]) -> ImageEvidenceOutcome:
        """获取图片证据，同时回传"COS 截图是否因未配置端点被跳过"（#83）。

        若已有有效缓存（描述未变更）则不重复下载/读图。

        Args:
            task_data: 任务数据 dict（含 description / title / urId 等）。
        """
        urid = self._task_urid(task_data)
        if urid is None:
            return ImageEvidenceOutcome()
        description = task_data.get("description", "")
        title = task_data.get("title", "")
        desc_hash = self._description_hash(description)

        # 1. 已有有效缓存 → 直接返回
        cached = self._load_cached_evidence(int(urid), desc_hash)
        if cached:
            return ImageEvidenceOutcome(cached)

        # 2+N. 无图片 / 下载失败 / 没读到文字 → 空文本（skipped_cos 照实回传）
        downloaded = await self.download_images(int(urid), description)
        evidence_list = await self._read_images(list(downloaded.paths))
        if not evidence_list:
            return ImageEvidenceOutcome(skipped_cos=downloaded.skipped_cos)

        # 缓存（含描述 hash）
        self._save_evidence(
            int(urid), self._evidence_payload(int(urid), title, desc_hash, evidence_list)
        )
        return ImageEvidenceOutcome(
            self._evidence_text(evidence_list), skipped_cos=downloaded.skipped_cos
        )

    async def get_image_evidence(self, task_data: dict[str, Any]) -> str:
        """获取单起故障的图片证据文本（无证据时空串）。

        COS 截图因端点未配置被跳过时抛 `ImageServiceNotConfigured`——调用方必须
        把这件事登记进产物降级清单（#83）；`partial_text` 里是同时读到的其他来源证据。
        无图片、下载失败或视觉读图失败仍按既有约定返回空串。
        """
        outcome = await self.collect_image_evidence(task_data)
        if outcome.skipped_cos:
            raise ImageServiceNotConfigured(outcome.skipped_cos, outcome.text)
        return outcome.text
