"""图片证据提取模块 - 把故障单描述中的 ${tenantCosEndpoint} 占位符图片解析、下载，并用视觉 LLM 读取内容。

背景:
    研发云故障单 API 返回的 comments(描述) 中，图片 URL 是前端占位符形式:
        ${tenantCosEndpoint}/cos-devspace/task/default_add/<uuid>/<file>
    之前因占位符无法解析，LLM 分析时读不到图片，常得出"信息不足/无法定位"的结论。

    已确认 ${tenantCosEndpoint} 的真实值 = https://dev.iwhalecloud.com，图片公开可访问(无需 token)。
    本模块把"图片下载 + 视觉读图 + 证据缓存"集成为可复用能力，
    供 AnalysisPipeline 在单起复盘时自动调用。

用法:
    from src.analyzer.image_evidence import ImageEvidenceExtractor
    extractor = ImageEvidenceExtractor()
    evidence = await extractor.get_image_evidence(task_data)  # -> 证据文本 或 ""
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from loguru import logger

from src.utils.atomic_io import atomic_write_json

COS_ENDPOINT = "https://dev.iwhalecloud.com"

#: 视觉读图默认模型。自检的席位枚举（`src/analyzer/model_seats.py`）也读这个常量，
#: 两处写两个模型名会让"自检查的席位"与"读图实际用的席位"对不上。
DEFAULT_VISION_MODEL = "local-qwen3.8-27b"
# 匹配占位符(${tenantCosEndpoint})或已解析(dev.iwhalecloud.com)的 cos-devspace 图片引用
# 捕获 (uuid, filename)，支持 task/default_add/... 或 task/<id>/... 路径
_PLACEHOLDER_RE = re.compile(
    r"(?:\$\{tenantCosEndpoint\}|https://dev\.iwhalecloud\.com)"
    r"/cos-devspace/task/([^/\s]+)/([^/\s]+)/([^)\s]+)"
)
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
    """从描述中提取 (taskpath, uuid, filename) 图片引用列表。

    taskpath 为 cos-devspace/task/ 下的子路径段（如 default_add 或任务号）。
    """
    return [(tp, uuid, fname) for tp, uuid, fname in _PLACEHOLDER_RE.findall(description or "")]


def resolve_url(taskpath: str, uuid: str, filename: str) -> str:
    """把图片引用解析为真实可访问 URL。"""
    return f"{COS_ENDPOINT}/cos-devspace/task/{taskpath}/{uuid}/{filename}"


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
        vision_model: str = DEFAULT_VISION_MODEL,
        timeout: int = 60,
    ) -> None:
        """初始化。

        Args:
            out_dir: 图片/证据缓存目录（默认 output/cos_images）。
            api_key: 视觉 LLM API key（默认从配置读取）。
            base_url: 视觉 LLM base_url（默认从配置读取）。
            vision_model: 视觉模型名。
            timeout: 下载/读图超时秒数。
        """
        self._out_dir = out_dir or _OUT_DIR
        self._api_key = api_key
        self._base_url = base_url
        self._vision_model = vision_model
        self._timeout = timeout

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _load_llm_config(self) -> tuple[str, str]:
        """从 ConfigManager 读取 LLM 配置（视觉模型走同一 whalecloud 代理）。"""
        if self._api_key and self._base_url:
            return self._api_key, self._base_url
        from src.config.manager import ConfigManager

        # validate=False：这里只是取 llm 段的两个字段，整套 api 段凭据检查不该由
        # 一个子组件触发——否则"缺 DEVCLOUD_ACCESS_TOKEN"会报在这里，而报错的组件根本不碰
        # 研发云。凭据校验归入口（CLI 走 load_config_or_exit；API 侧尚未接，见 issue #27）。
        config = ConfigManager().load(validate=False).llm
        return config.api_key, config.base_url

    # ------------------------------------------------------------------
    # 图片下载
    # ------------------------------------------------------------------
    async def _download_one(self, url: str, dest: Path, urid: int) -> bool:
        """下载单张图片到 `dest`；成功写盘返回 True。

        失败只记 WARNING 并返回 False —— 单张图下载失败继续下一张（COS 侧的网络/
        证书/解码异常类型不可枚举，见 `noqa: BLE001`）。
        """
        import httpx

        try:
            # 异步下载：避免在事件循环内阻塞，拖慢批量并发分析
            async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=True) as client:
                response = await client.get(url)
            if response.status_code == 200 and response.content:
                dest.write_bytes(response.content)
                return True
            logger.warning(
                "[图片证据] {urid} 图片下载失败 HTTP {status}",
                urid=urid,
                status=response.status_code,
            )
        except Exception as e:  # noqa: BLE001 单张图下载失败继续下一张；COS 侧网络/证书/解码异常类型不可枚举
            logger.warning("[图片证据] {urid} 图片下载异常: {err}", urid=urid, err=str(e)[:80])
        return False

    @staticmethod
    def _image_dest(urid_dir: Path, index: int, fname: str) -> Path:
        """第 `index` 张图的落盘路径。"""
        return urid_dir / f"image_{index}{Path(fname).suffix or '.img'}"

    @staticmethod
    def _usable(path: Path) -> bool:
        """图片文件是否可用：存在且非空（空文件当作下载失败）。"""
        return path.exists() and path.stat().st_size > 0

    async def download_images(self, urid: int, description: str) -> list[Path]:
        """下载单子的占位符图片，返回已存在的图片路径列表（断点续传）。

        图片保存为 <out_dir>/<urid>/image_<i><ext>。
        """
        refs = extract_image_refs(description)
        if not refs:
            return []

        urid_dir = self._out_dir / str(urid)
        urid_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []

        for i, (taskpath, uuid, fname) in enumerate(refs, 1):
            dest = self._image_dest(urid_dir, i, fname)
            # 断点续传：已存在且非空则跳过下载
            if not self._usable(dest):
                await self._download_one(resolve_url(taskpath, uuid, fname), dest, urid)
            if self._usable(dest):
                paths.append(dest)
        return paths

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
            api_key, base_url = self._load_llm_config()
            if not api_key:
                return ""
            data_url = self._image_data_url(image_path)
            return await self._call_vision(api_key, base_url, self._vision_model, data_url)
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

    async def get_image_evidence(self, task_data: dict[str, Any]) -> str:
        """获取单起故障的图片证据文本。

        若已有有效缓存（描述未变更）则直接返回；否则下载图片 + 视觉读图 + 缓存。
        无占位符图片或失败时返回空串。

        Args:
            task_data: 任务数据 dict（含 description / title / urId 等）。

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

        # 2+N. 无占位符图片 / 下载失败 / 没读到文字 → 都返回空
        image_paths = await self.download_images(int(urid), description)
        evidence_list = await self._read_images(image_paths)
        if not evidence_list:
            return ""

        # 缓存（含描述 hash）
        self._save_evidence(
            int(urid), self._evidence_payload(int(urid), title, desc_hash, evidence_list)
        )
        return self._evidence_text(evidence_list)
