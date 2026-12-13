"""产物定位、合法性与内容指纹（AC-4 / AC-20）。

文件优先、缓存兜底，但**只在文件不存在时**回退：文件存在却读不动/不是合法 JSON，
说明本地状态已经不一致，静默改用缓存会让审计里的 `artifact_sha256` 与用户以为在读的
文件脱钩。两种来源的哈希口径不同（文件 = 原始字节，缓存 = canonical JSON），审计按
`artifact_path` 区分来源，不做跨来源相等断言。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from src.config.manager import REPO_ROOT
from src.publish.models import ArtifactInvalidError, ArtifactMissingError

_LIST_KEYS = ("root_causes", "improvements")


class AnalysisCache(Protocol):
    """只用到缓存的一个读口，便于测试注入。"""

    def load_analysis(self, task_id: int) -> Any: ...


@dataclass(frozen=True)
class LoadedArtifact:
    payload: dict[str, Any]
    path: str
    sha256: str


def normalize_task_no(task_no: str) -> str:
    """去前导零的规范单号（锁 / 产物名 / 审计同一口径）。"""
    return str(int(task_no))


def _validate(payload: Any, *, source: str) -> dict[str, Any]:
    """只判结构型损坏：顶层非对象，或两条列表键存在但非列表。

    键缺失不算损坏——那是"这次分析没有产出该章节"，交给模板层落到 `empty_conclusion`，
    与"文件坏了"是两种语义。
    """
    if not isinstance(payload, dict):
        raise ArtifactInvalidError(f"{source} 顶层不是对象（实际 {type(payload).__name__}）")
    for key in _LIST_KEYS:
        if key in payload and not isinstance(payload[key], list):
            bad = type(payload[key]).__name__
            raise ArtifactInvalidError(f"{source} 的 {key} 不是列表（实际 {bad}）")
    return payload


def _load_file(path: Path) -> LoadedArtifact:
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise ArtifactInvalidError(f"产物文件不可读：{path}（{e}）") from e
    try:
        payload = json.loads(raw)
    except ValueError as e:
        raise ArtifactInvalidError(
            f"产物文件不是合法 JSON：{path}。重跑 fault-review 覆盖产物，"
            f"或删除该文件后重跑（缓存回退只在文件不存在时生效）：{e}"
        ) from e
    return LoadedArtifact(
        payload=_validate(payload, source=str(path)),
        path=str(path),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _load_cache(cache: AnalysisCache, task_id: int, normalized: str) -> LoadedArtifact | None:
    label = f"cache:analysis/{normalized}"
    try:
        payload = cache.load_analysis(task_id)
    except Exception as e:  # 缓存损坏（含缺表）与 data 非法 JSON 同类
        raise ArtifactInvalidError(f"缓存读取失败（{label}）：{e}") from e
    if payload is None:
        return None
    validated = _validate(payload, source=label)
    try:
        canonical = json.dumps(
            validated,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as e:
        raise ArtifactInvalidError(f"{label} 含无法序列化为 JSON 的内容：{e}") from e
    return LoadedArtifact(
        payload=validated,
        path=label,
        sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


def _artifact_path(root: Path, normalized: str) -> Path:
    path = root / "review" / f"review_{normalized}.json"
    if path.is_symlink():
        # 跟随软链会把别的单号的产物当成本单结论发布（审计里 artifact_path 还指向本单）。
        raise ArtifactInvalidError(
            f"产物路径是符号链接：{path}。publish 只读本单的普通文件，请检查该路径。"
        )
    return path


def _from_cache(cache: AnalysisCache | None, normalized: str) -> LoadedArtifact | None:
    if cache is None:
        return None
    return _load_cache(cache, int(normalized), normalized)


def load_artifact(
    task_no: str,
    cache: AnalysisCache | None,
    output_root: Path | None = None,
) -> LoadedArtifact:
    """按"文件 → 缓存"取产物；两处皆无 ⇒ `ArtifactMissingError`。"""
    normalized = normalize_task_no(task_no)
    root = Path(output_root) if output_root is not None else REPO_ROOT / "output"
    path = _artifact_path(root, normalized)
    if path.exists():
        return _load_file(path)

    loaded = _from_cache(cache, normalized)
    if loaded is not None:
        return loaded
    raise ArtifactMissingError(
        f"未找到复盘产物：{path}（缓存 cache:analysis/{normalized} 同样为空）。"
        f"请先运行 fault-review {normalized} 生成产物。"
    )
