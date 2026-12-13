"""复盘分析结果数据加载 - 从 output/progress_*.json 读取分析结果，支持批次隔离、帕累托降序、内部平台链接、规范条款内容。

数据来源:
- output/progress_*.json: 每起缺陷的分析结果
- output/all_analysis_*.json: 每次分析运行的批次汇总
- output/batches.json: 显式批次索引（可选）
- output/annotations.json: 批次批注（可选）
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

_OUT_DIR = Path(__file__).parent.parent.parent / "output"

# 内部平台缺陷明细页 URL 模板（可用环境变量覆盖）
_DEFAULT_URL_TEMPLATE = "https://platform.example.com/portal/devspace/spa/task/pc/{urId}"

# 未归档批次名称
_UNFILED_BATCH_NAME = "⚠️ 未归档"


# ---------------------------------------------------------------------------
# 复盘记录加载
# ---------------------------------------------------------------------------
def load_review_records() -> dict[int, dict[str, Any]]:
    """加载所有复盘分析结果（progress_*.json）。"""
    recs: dict[int, dict[str, Any]] = {}
    for fp in _OUT_DIR.glob("progress_*.json"):
        try:
            with fp.open(encoding="utf-8") as fh:
                rec = json.load(fh)
            if rec.get("urId"):
                recs[rec["urId"]] = rec
        except Exception:
            continue
    return recs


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
# 批次加载与推断
# ---------------------------------------------------------------------------
#: 时间戳正则：all_analysis_YYYYMMDD_HHMMSS.json
_TIMESTAMP_PATTERN = re.compile(r"(\d{8})_(\d{6})")


def _is_pending_rebuild(rec: dict[str, Any]) -> bool:
    """该单是否是"结论域复审撤销、待重建"状态。"""
    return (rec.get("conclusion_review") or {}).get("conclusion_status") == "pending_rebuild"


def _keep_in_batch(rec: dict[str, Any]) -> bool:
    """该单是否计入批次：有 urId、无 error，且（有根因 或 待重建）。

    待重建的空结论单必须保留 —— 结论域复审不该因为"没根因"就把单丢掉。
    """
    if not rec.get("urId") or rec.get("error"):
        return False
    return bool(rec.get("root_causes")) or _is_pending_rebuild(rec)


def _parse_created_at(stem: str) -> tuple[str, str]:
    """从文件名推断 `(created_at, batch_id 后缀)`；无时间戳时给空串 + 原 stem。

    ⚠️ 两件事**独立判定**，不要合并：
    - `batch_id` 后缀只看"正则是否匹配"（匹配就用 `YYYYMMDD-HHMMSS`，哪怕它是
      非法时间，如 `20261332_250000`）；
    - `created_at` 还要求能被 `strptime` 解析。
    旧实现就是这个行为，合并会让非法时间戳文件的 batch_id 从
    `batch-20261332-250000` 变成 `batch-all_analysis_...`。
    """
    matched = _TIMESTAMP_PATTERN.search(stem)
    if not matched:
        return "", stem
    date_part, time_part = matched.group(1), matched.group(2)
    suffix = f"{date_part}-{time_part}"
    try:
        created_at = datetime.strptime(f"{date_part} {time_part}", "%Y%m%d %H%M%S").strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except ValueError:
        return "", suffix
    return created_at, suffix


def _load_analysis_file(fp: Path) -> dict[str, Any] | None:
    """读一个 all_analysis_*.json；坏文件返回 None（跳过，不中断整批）。

    ⚠️ 只有 `json.load` 被 try 包住 —— 与原实现一致。若文件合法但顶层不是 dict
    （比如 `[1,2]`），`json.load` 成功返回 list，随后 `data.get(...)` 会抛
    AttributeError。这看着"不稳健"，但**它是既有行为**：本批次只做等价重构，
    顺手加 `isinstance(data, dict)` 会让这条路径从"抛异常"变成"静默跳过"，
    属于行为变更，不该由重构提交承担（要做应当独立修复并补测试）。
    """
    try:
        with fp.open(encoding="utf-8") as fh:
            data: dict[str, Any] = json.load(fh)
    except Exception:
        return None
    return data


def _batch_entry(fp: Path, data: dict[str, Any]) -> dict[str, Any] | None:
    """单文件 → 批次条目；没有任何合格单时返回 None（该文件不进批次列表）。"""
    urids = [r.get("urId") for r in data.get("results", []) if _keep_in_batch(r)]
    if not urids:
        return None
    created_at, suffix = _parse_created_at(fp.stem)
    name = f"分析批次 {created_at}" if created_at else fp.stem
    return {
        "batch_id": f"batch-{suffix}",
        "name": name,
        "created_at": created_at,
        "source": fp.name,
        "urids": urids,
        "count": len(urids),
    }


def _read_all_analysis_batches() -> list[dict[str, Any]]:
    """从 all_analysis_*.json 文件名时间戳推断批次。"""
    batches: list[dict[str, Any]] = []
    for fp in sorted(_OUT_DIR.glob("all_analysis_*.json")):
        data = _load_analysis_file(fp)
        if data is None:
            continue
        entry = _batch_entry(fp, data)
        if entry is not None:
            batches.append(entry)
    return batches


def _infer_unfiled_batch(known_urids: set[int]) -> list[dict[str, Any]]:
    """孤儿 progress（不在任何已知批次中）归入未归档批次。"""
    all_urids = set(load_review_records().keys())
    orphan = sorted(all_urids - known_urids)
    if not orphan:
        return []
    return [
        {
            "batch_id": "batch-unfiled",
            "name": _UNFILED_BATCH_NAME,
            "created_at": "",
            "source": "progress_*.json（未归档）",
            "urids": orphan,
            "count": len(orphan),
        }
    ]


def _load_explicit_batches() -> list[dict[str, Any]]:
    """读 batches.json 里的显式批次；文件不存在或损坏都返回 `[]`（回退推断）。"""
    batches: list[dict[str, Any]] = _read_json_key(_OUT_DIR / "batches.json", "batches") or []
    return batches


def _merge_unfiled_batches(batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把孤儿 progress 归入"未归档"批次（无孤儿时原样返回）。"""
    known_urids = {u for b in batches for u in b.get("urids", [])}
    return batches + _infer_unfiled_batch(known_urids)


def load_batches() -> list[dict[str, Any]]:
    """加载批次列表（优先级：batches.json > all_analysis 推断 > 孤儿归并）。

    返回按 created_at 排序的批次列表。
    """
    batches = _load_explicit_batches() or _read_all_analysis_batches()
    batches = _merge_unfiled_batches(batches)
    # 排序：有 created_at 的按时间升序，无时间戳的排最后
    batches.sort(key=lambda b: b.get("created_at") or "9999")
    return batches


def save_batches(batches: list[dict[str, Any]]) -> None:
    """原子写批次索引（tmp + replace），按 batch_id 去重。"""
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    # 按 batch_id 去重（保留最后一次）
    dedup: dict[str, dict[str, Any]] = {}
    for b in batches:
        dedup[b["batch_id"]] = b
    payload = {"batches": list(dedup.values())}
    tmp_file = _OUT_DIR / "batches.json.tmp"
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(_OUT_DIR / "batches.json")


# ---------------------------------------------------------------------------
# 批次批注
# ---------------------------------------------------------------------------
def _read_json_key(path: Path, key: str) -> Any:
    """读 JSON 文件里的某个键；文件不存在、损坏、或形状不是 dict 都返回 None。

    ⚠️ `except Exception` 是刻意的：这些是**用户可编辑的数据文件**
    （batches.json / annotations.json），手工改坏、半截写入、编码错误都可能出现，
    任何一个都不该让整个看板崩掉 —— 一律按"没有这份数据"处理。
    """
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload.get(key)
    except Exception:
        return None


def load_annotations() -> dict[str, list[dict[str, Any]]]:
    """加载批次批注，过滤掉不存在的 batch_id。"""
    annotations = _read_json_key(_OUT_DIR / "annotations.json", "annotations") or {}
    # 过滤掉不存在的 batch_id
    valid_ids = {b["batch_id"] for b in load_batches()}
    return {bid: anns for bid, anns in annotations.items() if bid in valid_ids}


def add_annotation(batch_id: str, text: str) -> None:
    """给指定批次添加一条批注。"""
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    annotations_file = _OUT_DIR / "annotations.json"
    if annotations_file.exists():
        try:
            data = json.loads(annotations_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {}
    annotations = data.setdefault("annotations", {})
    anns = annotations.setdefault(batch_id, [])
    anns.append(
        {
            "id": f"a{int(datetime.now().timestamp() * 1000)}",
            "text": text,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    tmp_file = _OUT_DIR / "annotations.json.tmp"
    tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(annotations_file)


# ---------------------------------------------------------------------------
# 内部平台链接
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
        "内部平台链接": build_detail_url(urid),
        "处理耗时(秒)": round(rec.get("processing_time", 0), 1),
    }


def build_detail_df(recs: dict[int, dict[str, Any]]) -> pd.DataFrame:
    """构建缺陷明细表（含内部平台链接列，支持筛选）。"""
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
