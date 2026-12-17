"""复盘数据的 DataFrame 构建（纯函数，不做文件 I/O）。

从 `src/ui/review_data.py` 拆出（2026-12-17，Gate 4 `many-exports`）：
原文件把"读写 output/ 文件"与"把记录渲染成 DataFrame/链接"两半装在一起，
公开函数 13 个超过 10 的门槛。本模块只放渲染侧（8 个公开函数），文件读写
留在 `review_data`。

⚠️ `review_data` 仍 re-export 本模块全部公开名字——既有导入
（`from src.ui.review_data import build_summary_df` 等）一行都不用改。
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Any

import pandas as pd

# 内部平台缺陷明细页 URL 模板（可用环境变量覆盖）
_DEFAULT_URL_TEMPLATE = "https://platform.example.com/portal/devspace/spa/task/pc/{urId}"


def primary_cause(rec: dict[str, Any]) -> str:
    """获取首要根因类型。"""
    rcs = rec.get("root_causes", [])
    if not rcs:
        # 结论域全撤单：区分"复审撤销待重建"与"本来无结论"（防统计口径混淆）
        if (rec.get("conclusion_review") or {}).get("conclusion_status") == "pending_rebuild":
            return "复审撤销待重建"
        return "无根因"
    return str(rcs[0].get("cause_type", "未知"))


# ---------------------------------------------------------------------------
# 缺陷详情链接
# ---------------------------------------------------------------------------
def build_detail_url(urid: int) -> str:
    """生成内部平台缺陷明细页链接。"""
    template = os.environ.get("RDEV_DETAIL_URL_TEMPLATE", _DEFAULT_URL_TEMPLATE)
    return template.replace("{urId}", str(urid))


# ---------------------------------------------------------------------------
# 统计 DataFrame 构建
# ---------------------------------------------------------------------------
def _empty_pareto_df(label_col: str) -> pd.DataFrame:
    """空表骨架：计数列 int64、累计占比 float64（让 Streamlit 空态也有正确 dtype）。"""
    count_col = "覆盖缺陷数" if label_col == "改进措施" else "缺陷数"
    return pd.DataFrame(
        {col: pd.Series(dtype="int64") for col in [label_col, count_col, "占比(%)"]}
        | {"累计占比(%)": pd.Series(dtype="float64")}
    )


def _pareto_df(
    items: list[tuple[str, int]],
    label_col: str,
) -> pd.DataFrame:
    """`(名称, 计数)` 列表 → 帕累托表（按计数降序 + 占比 + 累计占比）。"""
    total = sum(cnt for _, cnt in items)
    rows = [
        {label_col: name, "计数": cnt, "占比(%)": round(cnt / total * 100, 1)}
        for name, cnt in sorted(items, key=lambda x: x[1], reverse=True)
    ]
    df = pd.DataFrame(rows)
    df["累计占比(%)"] = (df["计数"].cumsum() / df["计数"].sum() * 100).round(1)
    return df


def build_summary_df(recs: dict[int, dict[str, Any]]) -> pd.DataFrame:
    """构建根因分布统计（按缺陷数降序 + 累计占比，用于帕累托图）。"""
    if not recs:
        return _empty_pareto_df("根因类型")
    cause_counter = Counter(primary_cause(rec) for rec in recs.values())
    return _pareto_df(list(cause_counter.items()), "根因类型").rename(columns={"计数": "缺陷数"})


def _measure_names(rec: dict[str, Any]) -> list[str]:
    """单条记录里的改进措施文本，**保首次出现顺序**去重（空措施记为"未填写"）。

    ⚠️ 必须返回保序的 list，不能返回 set。`Counter.update` 按插入顺序建键，
    后续 `sorted(key=count, reverse=True)` 是**稳定**排序 —— 所以计数相同的
    措施，最终顺序完全由插入顺序决定。返回 set 会让同计数措施的次序随哈希
    种子漂移，帕累托图的长条顺序就变了（测试未必红，图会变）。
    """
    names: list[str] = []
    for imp in rec.get("improvements") or []:
        measure = str(imp.get("measure", "")).strip() or "未填写"
        if measure not in names:
            names.append(measure)
    return names


def _count_measures(recs: dict[int, dict[str, Any]]) -> Counter[str]:
    """聚合改进措施：同一单内相同文本只计一次（计数即"覆盖缺陷数"）。"""
    counter: Counter[str] = Counter()
    for rec in recs.values():
        counter.update(_measure_names(rec))
    return counter


def build_improvement_summary_df(recs: dict[int, dict[str, Any]]) -> pd.DataFrame:
    """构建改进措施分布统计（按措施文本聚合，单内去重，帕累托降序 + 累计占比）。

    统计口径：计数为"覆盖缺陷数"——同一缺陷单内出现多条相同措施文本只计
    一次，衡量该措施覆盖多少起缺陷；占比与累计占比以覆盖计数总和为分母
    （帕累托标准口径，累计线终点为 100%）。
    """
    if not recs:
        return _empty_pareto_df("改进措施")
    measure_counter = _count_measures(recs)
    if not measure_counter:
        return _empty_pareto_df("改进措施")
    return _pareto_df(list(measure_counter.items()), "改进措施").rename(
        columns={"计数": "覆盖缺陷数"}
    )


def _tally_rules(recs: dict[int, dict[str, Any]]) -> tuple[Counter[str], dict[str, str]]:
    """聚合违规：`(rule_id 计数, rule_id → 首次出现的 rule_name)`。"""
    counter: Counter[str] = Counter()
    names: dict[str, str] = {}
    for rec in recs.values():
        for violation in rec.get("violations", []):
            rule_id = violation.get("rule_id", "未知")
            counter[rule_id] += 1
            names.setdefault(rule_id, violation.get("rule_name", ""))
    return counter, names


def build_violation_df(recs: dict[int, dict[str, Any]]) -> pd.DataFrame:
    """构建规范违规分布（含条款内容，按 rule_id 聚合，rule_name 取首次值）。"""
    rule_counter, rule_names = _tally_rules(recs)
    if not rule_counter:
        return pd.DataFrame(
            {"规范条款": pd.Series(dtype="object"), "条款内容": pd.Series(dtype="object")}
            | {"违规次数": pd.Series(dtype="int64")}
        )
    return pd.DataFrame(
        [
            {"规范条款": rid, "条款内容": rule_names.get(rid, ""), "违规次数": count}
            for rid, count in rule_counter.most_common()
        ]
    )


def _root_cause_brief(root_causes: list[dict[str, Any]]) -> str:
    """根因摘要：前两条 `类型:描述前60字`，分号连接。"""
    return "; ".join(
        f"{rc.get('cause_type', '')}:{rc.get('description', '')[:60]}" for rc in root_causes[:2]
    )


def _improvement_brief(improvements: list[dict[str, Any]]) -> str:
    """改进建议摘要：前三条 `[优先级]措施前50字`，分号连接。"""
    return "; ".join(
        f"[{imp.get('priority', '')}]{imp.get('measure', '')[:50]}" for imp in improvements[:3]
    )


def _detail_row(urid: int, rec: dict[str, Any]) -> dict[str, Any]:
    """单起缺陷 → 明细表一行。"""
    root_causes = rec.get("root_causes", [])
    improvements = rec.get("improvements", [])
    violations = rec.get("violations", [])
    return {
        "urId": urid,
        "标题": rec.get("title", ""),
        "首要根因": primary_cause(rec),
        "根因数": len(root_causes),
        "根因摘要": _root_cause_brief(root_causes),
        "规范违规": "; ".join(v.get("rule_id", "") for v in violations),
        "违规数": len(violations),
        "改进建议数": len(improvements),
        "改进建议摘要": _improvement_brief(improvements),
        "有代码变更": "是" if rec.get("has_code_change") else "否",
        "缺陷详情链接": build_detail_url(urid),
        "处理耗时(秒)": round(rec.get("processing_time", 0), 1),
    }


def build_detail_df(recs: dict[int, dict[str, Any]]) -> pd.DataFrame:
    """构建缺陷明细表（含缺陷详情链接列，支持筛选）。"""
    return pd.DataFrame([_detail_row(urid, rec) for urid, rec in recs.items()])


def get_detail_by_urid(recs: dict[int, dict[str, Any]], urid: int) -> dict[str, Any]:
    """获取单起缺陷的完整详情。"""
    rec = recs.get(urid)
    if not rec:
        return {}
    return rec


# ---------------------------------------------------------------------------
# 聚类散点图数据（#43 接线）
# ---------------------------------------------------------------------------
def build_cluster_scatter_data(
    recs: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    """从复盘记录里抽出聚类散点图所需的（embedding, label, urId, metadata）四元组。

    返回 `None` 表示**这批数据没有向量/簇分配**，调用方必须据此**不渲染**散点图
    （而不是渲染一张空图或占位图——那等于用一张图冒充一次降维）。

    判据取"每单都同时带非空 `embedding` 与 `cluster_label`"：只带其中一样的记录
    无法参与降维（`prepare_data` 要求三个列表等长），混进来只会让整张图抛异常。

    排序按 urId：UMAP 的 `random_state` 固定，但输入顺序变了坐标就会变，
    排序让同一批数据每次渲染出同一张图（也便于测试断言）。
    """
    embeddings: list[list[float]] = []
    labels: list[int] = []
    task_ids: list[str] = []
    metadata: list[dict[str, Any]] = []

    for urid in sorted(recs):
        rec = recs[urid]
        embedding = rec.get("embedding")
        label = rec.get("cluster_label")
        if not embedding or label is None:
            continue
        embeddings.append(list(embedding))
        labels.append(int(label))
        task_ids.append(str(urid))
        metadata.append(
            {
                "root_cause": primary_cause(rec),
                "is_violation": bool(rec.get("violations")),
            }
        )

    if len(embeddings) < 2:
        # UMAP 在 n_samples < 2 时无意义（也拿不到 2D 坐标）；1 个点不构成散点图。
        return None

    return {
        "embeddings": embeddings,
        "labels": labels,
        "task_ids": task_ids,
        "metadata": metadata,
    }
