"""聚类有效性基线：在小样本上对比「纯故障文本」vs「根因特征」的 HDBSCAN 聚类质量。

用途：全量年度聚类前，先验证特征（文本）与 HDBSCAN 参数的合理性。产出每个
(特征模式, min_cluster_size, min_samples) 组合的簇数、噪声率与 silhouette。

用法：
    python scripts/eval_clustering_baseline.py data/a.json data/b.json
    python scripts/eval_clustering_baseline.py "output/review/review_*.json" \
        --modes clean,root_cause --min-cluster-sizes 2,3,5 --min-samples 1,2
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np


def _expand_input(pattern: str) -> list[Path]:
    """单个输入模式展开为文件列表（通配符走 glob，否则按字面路径）。"""
    if any(c in pattern for c in "*?["):
        return sorted(Path().glob(pattern))
    return [Path(pattern)]


def _has_cluster_fields(data: dict[str, Any]) -> bool:
    return bool(data.get("root_causes") or data.get("labels"))


def _load_one(path: Path) -> dict[str, Any] | None:
    """读取一个复盘 JSON；不是含 labels/root_causes 的 dict 返回 None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict):
        data = data.get("result", data)
    if isinstance(data, dict) and _has_cluster_fields(data):
        return data
    return None


def _load_records(patterns: list[str]) -> list[dict[str, Any]]:
    files: list[Path] = []
    for pattern in patterns:
        files.extend(_expand_input(pattern))
    records: list[dict[str, Any]] = []
    for path in files:
        record = _load_one(path)
        if record is not None:
            records.append(record)
    return records


def _non_empty(values: Any) -> list[Any]:
    return list(values or [])


def _cause_text(cause: Any) -> str:
    if not isinstance(cause, dict):
        return ""
    return f"{cause.get('cause_type', '')} {cause.get('description', '')}".strip()


def _label_name(label: Any) -> str:
    if not isinstance(label, dict):
        return ""
    return str(label.get("name") or "")


def _root_cause_text(record: dict[str, Any]) -> str:
    parts = [_cause_text(c) for c in _non_empty(record.get("root_causes"))]
    parts += [_label_name(label) for label in _non_empty(record.get("labels"))]
    return " ".join(filter(None, parts)).strip()


def _text_of(record: dict[str, Any], mode: str) -> str:
    if mode == "root_cause":
        return _root_cause_text(record)
    # clean：标题 + 描述（纯故障文本基线）
    return f"{record.get('title', '')} {record.get('description', '')}".strip()


async def _embed(texts: list[str]) -> np.ndarray:
    from src.config.manager import ConfigManager
    from src.embedding.generator import EmbeddingGenerator

    manager = ConfigManager()
    manager.load(validate=False)
    emb = manager.get_config().embedding
    gen = EmbeddingGenerator(
        provider=emb.provider,
        model=emb.model,
        api_key=emb.api_key,
        base_url=emb.base_url,
        batch_size=emb.batch_size,
    )
    try:
        vectors = await gen.embed_batch(texts)
    finally:
        await gen.close()
    return np.asarray(vectors, dtype=float)


def _non_noise_indices(labels: list[int]) -> list[int]:
    return [i for i, lab in enumerate(labels) if lab != -1]


def _non_noise_values(labels: list[int], mask: list[int]) -> list[int]:
    return [labels[i] for i in mask]


def _cluster_count(labels: list[int]) -> int:
    return len(set(labels) - {-1})


def _silhouette(vectors: np.ndarray, labels: list[int]) -> float | None:
    from sklearn.metrics import silhouette_score

    mask = _non_noise_indices(labels)
    if len(mask) < 2:
        return None
    if _cluster_count(labels) < 2:
        return None
    try:
        score = silhouette_score(vectors[mask], _non_noise_values(labels, mask), metric="cosine")
    except Exception:  # noqa: BLE001 小样本/单样本簇可能算不出 silhouette
        return None
    return round(float(score), 4)


def _evaluate(vectors: np.ndarray, labels: list[int]) -> dict[str, Any]:
    n = len(labels)
    noise = sum(1 for lab in labels if lab == -1)
    return {
        "n": n,
        "n_clusters": _cluster_count(labels),
        "noise": noise,
        "noise_ratio": round(noise / n, 4) if n else 0.0,
        "silhouette": _silhouette(vectors, labels),
    }


def _run_hdbscan(vectors: np.ndarray, min_cluster_size: int, min_samples: int) -> list[int]:
    from src.clustering.analyzer import ClusterAnalyzer

    analyzer = ClusterAnalyzer(
        algorithm="hdbscan",
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        metric="cosine",
    )
    return list(analyzer.fit_predict(vectors).labels)


def _print_row(row: dict[str, Any]) -> None:
    print(
        f"{row['mode']:10s} mcs={row['min_cluster_size']} ms={row['min_samples']} "
        f"n={row['n']} clusters={row['n_clusters']} "
        f"noise_ratio={row['noise_ratio']} silhouette={row['silhouette']}"
    )


async def _evaluate_modes(
    records: list[dict[str, Any]],
    modes: list[str],
    sizes: list[int],
    samples: list[int],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for mode in modes:
        texts = [_text_of(r, mode) for r in records]
        vectors = await _embed(texts)
        for size in sizes:
            for sample in samples:
                labels = _run_hdbscan(vectors, size, sample)
                row = {
                    "mode": mode,
                    "min_cluster_size": size,
                    "min_samples": sample,
                    **_evaluate(vectors, labels),
                }
                results.append(row)
                _print_row(row)
    return results


def _parse_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_int_csv(value: str) -> list[int]:
    return [int(item) for item in _parse_csv(value)]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", help="复盘 JSON 路径或 glob 模式")
    parser.add_argument("--modes", default="clean,root_cause", help="特征模式，逗号分隔")
    parser.add_argument("--min-cluster-sizes", default="2,3,5", help="逗号分隔")
    parser.add_argument("--min-samples", default="1,2", help="逗号分隔")
    parser.add_argument("--output", default="", help="基线报告输出 JSON 路径（可选）")
    return parser


def _write_report(path: str, report: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"report -> {path}")


async def main() -> None:
    args = _build_parser().parse_args()
    records = _load_records(args.inputs)
    if not records:
        raise SystemExit("没有读到带 labels/root_causes 的复盘 JSON")
    results = await _evaluate_modes(
        records,
        _parse_csv(args.modes),
        _parse_int_csv(args.min_cluster_sizes),
        _parse_int_csv(args.min_samples),
    )
    report: dict[str, Any] = {"n_records": len(records), "results": results}
    if args.output:
        _write_report(args.output, report)


if __name__ == "__main__":
    asyncio.run(main())
