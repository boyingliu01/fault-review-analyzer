"""一次性调研脚本：读 SQL 缺陷 Excel → embedding → 聚类 → 出 Markdown 报告。

⚠️ 本文件是**早期一次性调研脚本**（与 `analyze_faults_v2.py` 同族），硬编码输入文件名
`SQL缺陷分析结果.xlsx`、只取前 10 条，且无测试。它的价值是留档"当初怎么做的"，
不是生产入口；生产链路是 `src/analyzer/pipeline.py`。

保留它的同时把 CCN 压到门禁线内（Gate 3：单函数 ≤ 5）：原 `analyze_faults` 是一个
160 行 / CCN 31 的巨型函数，按"读数据 → 加载配置 → 初始化组件 → 逐条处理 →
聚类 → 出报告"六段拆成同名子函数，**每段仍是原来那段代码**，没有改写逻辑。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import pandas as pd

from src.clustering.analyzer import ClusterAnalyzer
from src.config.manager import ConfigManager
from src.embedding.generator import EmbeddingGenerator
from src.rules.engine import RulesEngine

#: 参与分析的字段（Excel 列名 → 内部键名）。顺序即输出顺序。
FIELD_COLUMNS = (
    ("标题", "title"),
    ("引入原因", "reason"),
    ("引入环节", "stage"),
    ("问题类型", "problem_type"),
    ("是否SQL相关", "sql_related"),
)


def _banner(title: str, step: str) -> None:
    print(f"\n[{step}] {title}...")


def _cell(row: Any, column: str, default: str = "") -> str:
    """取一个单元格的字符串值；NaN/None 一律回落 `default`。"""
    if column not in row.index or pd.isna(row[column]):
        return default
    return str(row[column])


def read_tasks(path: str = "SQL缺陷分析结果.xlsx", limit: int = 10) -> pd.DataFrame:
    """读 Excel 并只取前 `limit` 行（调研脚本的既有口径）。"""
    _banner("读取Excel数据", "1/5")
    tasks = pd.read_excel(path).head(limit)
    print(f"    共读取 {len(tasks['泄露缺陷单号'])} 个故障单: {tasks['泄露缺陷单号'].tolist()}")
    return tasks


def load_config() -> Any:
    """读配置并打印关键项。"""
    _banner("加载配置", "2/5")
    config = ConfigManager().get_config()
    print(f"    Embedding Provider: {config.embedding.provider}")
    print(f"    Embedding Model: {config.embedding.model}")
    print(f"    Clustering Algorithm: {config.clustering.algorithm}")
    return config


def build_components(config: Any) -> tuple[EmbeddingGenerator, ClusterAnalyzer, RulesEngine]:
    """按配置构造三个组件。"""
    _banner("初始化组件", "3/5")
    embedding_gen = EmbeddingGenerator(
        provider=config.embedding.provider,
        model=config.embedding.model,
        api_key=config.embedding.api_key,
        base_url=config.embedding.base_url,
    )
    cluster_analyzer = ClusterAnalyzer(
        algorithm=config.clustering.algorithm,
        min_cluster_size=config.clustering.min_cluster_size,
        min_samples=config.clustering.min_samples,
        metric=config.clustering.metric,
    )
    return embedding_gen, cluster_analyzer, RulesEngine()


def _analysis_text(fields: dict[str, str]) -> str:
    """把各字段拼成喂给 embedding 的文本（保留原有顺序与字段名）。"""
    lines = [
        f"        标题: {fields['title']}",
        f"        引入原因: {fields['reason']}",
        f"        引入环节: {fields['stage']}",
        f"        问题类型: {fields['problem_type']}",
        f"        SQL相关: {fields['sql_related']}",
    ]
    return "\n".join(lines).strip()


async def _embed(embedding_gen: EmbeddingGenerator, task_id: int, text: str) -> list[float] | None:
    """单条 embedding；失败时打印并返回 None（原行为：该条不参与聚类）。"""
    try:
        embedding = await embedding_gen.embed_text(text)
    except Exception as exc:  # noqa: BLE001 - 调研脚本：任何失败都只跳过该条
        print(f"    [Embedding错误] Task {task_id}: {exc}")
        return None
    print(f"    [Embedding] Task {task_id} - 维度: {len(embedding)}")
    return embedding


def _check_rules(rules_engine: RulesEngine, task_id: int, task_dict: dict[str, str]) -> list[Any]:
    """单条规则检查；失败时打印并返回空列表。"""
    try:
        return rules_engine.check(task_dict) or []
    except Exception as exc:  # noqa: BLE001 - 调研脚本：任何失败都只跳过该条
        print(f"    [规则检查错误] Task {task_id}: {exc}")
        return []


async def process_task(
    row: Any, embedding_gen: EmbeddingGenerator, rules_engine: RulesEngine
) -> dict[str, Any]:
    """处理一行：取字段 → 拼文本 → embedding → 规则检查。"""
    task_id = int(row["泄露缺陷单号"])
    fields = {key: _cell(row, column) for column, key in FIELD_COLUMNS}
    fields["sql_related"] = _cell(row, "是否SQL相关", "N")
    text = _analysis_text(fields)
    embedding = await _embed(embedding_gen, task_id, text)
    task_dict = {k: fields[k] for k in ("title", "reason", "stage", "problem_type")}
    return {
        "task_id": task_id,
        **fields,
        "analysis_text": text,
        "embedding": embedding,
        "violations": _check_rules(rules_engine, task_id, task_dict),
    }


async def process_all(
    tasks: pd.DataFrame, embedding_gen: EmbeddingGenerator, rules_engine: RulesEngine
) -> list[dict[str, Any]]:
    """逐行处理（原行为：串行 await，不并发）。"""
    _banner("处理故障数据", "4/5")
    processed: list[dict[str, Any]] = []
    for _, row in tasks.iterrows():
        processed.append(await process_task(row, embedding_gen, rules_engine))
    return processed


def run_clustering(
    cluster_analyzer: ClusterAnalyzer, processed: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[Any], Any]:
    """对有效 embedding 做聚类，把簇标签写回任务；返回 (有效任务, embedding 列表, 结果)。"""
    _banner("执行聚类分析", "5/5")
    valid = [t for t in processed if t["embedding"] is not None]
    embeddings = [t["embedding"] for t in valid]
    result = cluster_analyzer.fit_predict(np.array(embeddings))
    for i, task in enumerate(valid):
        task["cluster"] = int(result.labels[i])
    print(f"    聚类结果: {len(set(result.labels))} 个簇")
    return valid, embeddings, result


def group_by_cluster(valid: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    """按簇 id 分组（插入序无关紧要，调用方会 sorted）。"""
    clusters: dict[int, list[dict[str, Any]]] = {}
    for task in valid:
        clusters.setdefault(task["cluster"], []).append(task)
    return clusters


def _overview_lines(processed: int, valid: int, clusters: int, config: Any) -> list[str]:
    return [
        "## 一、分析概览",
        "",
        f"- 总故障数: {processed}",
        f"- 有效分析数: {valid}",
        f"- 聚类数量: {clusters}",
        f"- Embedding模型: {config.embedding.model} ({config.embedding.provider})",
        f"- 聚类算法: {config.clustering.algorithm}",
        "",
    ]


def _violation_lines(violations: list[Any]) -> list[str]:
    if not violations:
        return ["**规则违规**: 否"]
    return ["**规则违规**: 是", *(f"  - {v.rule_name}: {v.description}" for v in violations)]


def _task_lines(task: dict[str, Any]) -> list[str]:
    """单个故障的 Markdown 段。"""
    return [
        f"#### 故障单 #{task['task_id']}",
        "",
        f"**标题**: {task['title'][:200]}...",
        "",
        f"**引入原因**: {task['reason']}",
        "",
        "| 字段 | 值 |",
        "|------|-----|",
        f"| 引入环节 | {task['stage']} |",
        f"| 问题类型 | {task['problem_type']} |",
        f"| SQL相关 | {task['sql_related']} |",
        f"| 所属聚类 | {task['cluster']} |",
        "",
        *_violation_lines(task["violations"]),
        "",
        "---",
        "",
    ]


def _cluster_lines(clusters: dict[int, list[dict[str, Any]]]) -> list[str]:
    lines = ["## 二、每个故障的详细分析", ""]
    for cluster_id, cluster_tasks in sorted(clusters.items()):
        lines.append(f"### 聚类 {cluster_id} ({len(cluster_tasks)} 个故障)")
        lines.append("")
        for task in cluster_tasks:
            lines.extend(_task_lines(task))
    return lines


def _joined(values: set[str]) -> str:
    """把一组字段值拼成 `a, b`；空集回落 `-`。"""
    return ", ".join(values) if values else "-"


def _cluster_row(cluster_id: int, cluster_tasks: list[dict[str, Any]]) -> str:
    stages = _joined({t["stage"] for t in cluster_tasks if t["stage"]})
    types = _joined({t["problem_type"] for t in cluster_tasks if t["problem_type"]})
    return f"| {cluster_id} | {len(cluster_tasks)} | {stages} | {types} |"


def _summary_lines(clusters: dict[int, list[dict[str, Any]]]) -> list[str]:
    lines = [
        "## 三、聚类结果汇总",
        "",
        "| 聚类ID | 故障数量 | 引入环节 | 问题类型 |",
        "|--------|----------|----------|----------|",
    ]
    lines.extend(_cluster_row(cid, ctasks) for cid, ctasks in sorted(clusters.items()))
    return lines


def _stage_stats(valid: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """按引入环节统计故障数与违规数。"""
    stats: dict[str, dict[str, int]] = {}
    for task in valid:
        bucket = stats.setdefault(task["stage"] or "未知", {"total": 0, "violations": 0})
        bucket["total"] += 1
        bucket["violations"] += len(task["violations"])
    return stats


def _stats_lines(valid: list[dict[str, Any]]) -> list[str]:
    lines = [
        "## 四、规则匹配统计",
        "",
        f"- 总违规数: {sum(len(t['violations']) for t in valid)}",
        "",
        "| 引入环节 | 故障数 | 违规数 |",
        "|----------|--------|--------|",
    ]
    for stage, stats in sorted(_stage_stats(valid).items()):
        lines.append(f"| {stage} | {stats['total']} | {stats['violations']} |")
    return lines


def build_report(
    processed: list[dict[str, Any]],
    valid: list[dict[str, Any]],
    result: Any,
    clusters: dict[int, list[dict[str, Any]]],
    config: Any,
) -> str:
    """拼出完整 Markdown 报告。"""
    lines = [
        "# 故障聚类分析详细报告",
        "",
        *_overview_lines(len(processed), len(valid), len(set(result.labels)), config),
        *_cluster_lines(clusters),
        *_summary_lines(clusters),
        "",
        *_stats_lines(valid),
    ]
    return "\n".join(lines)


def save_report(report_text: str, output_dir: Path = Path("./output")) -> Path:
    """写到 `output/fault_clustering_report.md`。"""
    output_dir.mkdir(exist_ok=True)
    report_path = output_dir / "fault_clustering_report.md"
    report_path.write_text(report_text, encoding="utf-8")
    print(f"\n报告已保存到: {report_path}")
    return report_path


async def analyze_faults() -> None:
    """主流程：六段串起来。"""
    print("=" * 80)
    print("故障聚类分析 - 详细报告")
    print("=" * 80)

    tasks = read_tasks()
    config = load_config()
    embedding_gen, cluster_analyzer, rules_engine = build_components(config)

    processed = await process_all(tasks, embedding_gen, rules_engine)
    valid, _embeddings, result = run_clustering(cluster_analyzer, processed)

    print("\n[6/6] 生成报告...")
    clusters = group_by_cluster(valid)
    report_text = build_report(processed, valid, result, clusters, config)
    save_report(report_text)

    print("\n" + "=" * 80)
    print(report_text)
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(analyze_faults())
