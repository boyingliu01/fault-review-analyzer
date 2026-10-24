"""对抽样样本串行批量跑程序分析（支持断点续跑）。

串行执行以保证结果正确（本地 LLM 模型偶发不稳定，并行会放大失败率）。
已通过重试机制处理偶发空/不完整响应。

用法:
  python scripts/run_sample_analysis.py all           # 跑全部 25 起（续跑跳过已完成的）
  python scripts/run_sample_analysis.py <urId> [urId] # 只跑指定单子
输出: output/sample_analysis_<timestamp>.json
"""

from __future__ import annotations

import asyncio
import glob
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

sys.path.insert(0, str(Path(__file__).parent.parent))

from loguru import logger

from src.analyzer import AnalysisPipeline, PipelineConfig, PipelineResult
from src.config.manager import ConfigManager

OUT_DIR = Path(__file__).parent.parent / "output"


def _is_done(rec: dict) -> bool:
    """这条记录算不算"已完成"：无 error 且有根因。"""
    return not rec.get("error") and bool(rec.get("root_causes"))


def _absorb(merged: dict[int, dict], rec: dict) -> None:
    """把一条已完成的记录并进映射（同 urId 后者覆盖前者）。"""
    if _is_done(rec):
        merged[rec["urId"]] = rec


def _read_json(f: str) -> Any:
    """读一个 JSON 文件；解析失败返回 None（整文件跳过）。"""
    try:
        with open(f, encoding="utf-8") as fh:
            loaded: Any = json.load(fh)
            return loaded
    except Exception:  # noqa: BLE001 损坏文件跳过
        return None


def _load_progress_files(merged: dict[int, dict]) -> None:
    """读取增量进度文件（每个单子一个）。"""
    for f in glob.glob(str(OUT_DIR / "progress_*.json")):
        rec = _read_json(f)
        if isinstance(rec, dict):
            _absorb(merged, rec)


def _load_batch_files(merged: dict[int, dict]) -> None:
    """读取批量输出文件（后读，同 urId 覆盖增量文件里的那条）。"""
    for f in glob.glob(str(OUT_DIR / "sample_analysis_*.json")):
        data = _read_json(f)
        if not isinstance(data, dict):
            continue
        for rec in data.get("results", []):
            _absorb(merged, rec)


def _load_existing_results() -> dict[int, dict]:
    """读取已有的输出文件，返回 urId -> 结果记录 的映射。"""
    merged: dict[int, dict] = {}
    _load_progress_files(merged)
    _load_batch_files(merged)
    return merged


def _save_progress(rec: dict) -> None:
    """每完成一个单子立即写入增量进度文件。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    f = OUT_DIR / f"progress_{rec['urId']}.json"
    with open(f, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=2)


def _has_code_change(task_data: dict) -> bool:
    """有没有代码变更：development 真值且 commits 真值（空 dict / 空 list 都算没有）。"""
    development = task_data.get("development")
    return bool(development and development.get("commits"))


_T = TypeVar("_T")


def _or_default(value: _T | None, default: _T) -> _T:
    """空值兜底（原实现里每个字段各写一次 `x or 默认值`，等价但占 7 分 CCN）。"""
    return value or default


def _record_lists(result: PipelineResult) -> dict:
    """结果里"列表类"字段的首批（空则空列表）。"""
    return {
        "labels": _or_default(result.labels, []),
        "root_causes": _or_default(result.root_causes, []),
        "violations": _or_default(result.violations, []),
    }


def _record_tail(result: PipelineResult) -> dict:
    """结果里"列表类"字段的末批（空则空列表）。"""
    return {
        "improvements": _or_default(result.improvements, []),
        "standard_matches": _or_default(result.standard_matches, []),
    }


def _record(result: PipelineResult) -> dict:
    """把 PipelineResult 压成落盘记录（各字段 `or 默认值` 的口径原样保留）。

    键顺序即落盘 JSON 的字段顺序，必须与拆分前一致：
    urId, error, processing_time, title, description, has_code_change, labels,
    root_causes, violations, code_change_analysis, improvements, standard_matches
    """
    task_data = _or_default(result.task_data, {})
    return {
        "urId": result.task_id,
        "error": result.error,
        "processing_time": result.processing_time,
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "has_code_change": _has_code_change(task_data),
        **_record_lists(result),
        "code_change_analysis": _or_default(result.code_change_analysis, {}),
        **_record_tail(result),
    }


async def run_one(pipeline: AnalysisPipeline, tid: int) -> dict:
    """串行跑单个 urId。"""
    logger.info(f"分析 urId={tid}")
    result = await pipeline.run_single(tid)
    return _record(result)


async def run_all(urids: list[int]) -> list[dict]:
    """串行跑所有 urId，跳过已完成的。"""
    config_manager = ConfigManager()
    config = config_manager.load()

    pipeline_config = PipelineConfig(
        use_cache=True,
        use_llm=True,
        generate_labels=True,
        analyze_root_cause=True,
        analyze_root_cause_deep=False,
        check_rules=True,
        match_standards=True,
        generate_report=False,
    )

    pipeline = AnalysisPipeline(config_manager, pipeline_config)
    async with pipeline:
        results = []
        for i, tid in enumerate(urids):
            try:
                rec = await run_one(pipeline, tid)
                results.append(rec)
                _save_progress(rec)  # 增量保存，防中途中断丢进度
                logger.info(
                    f"  [{i+1}/{len(urids)}] urId={tid} 完成: "
                    f"根因{len(rec['root_causes'])}个 违规{len(rec['violations'])}个 "
                    f"改进{len(rec['improvements'])}条 耗时{rec['processing_time']:.0f}s"
                )
            except Exception as e:
                logger.error(f"urId={tid} 异常: {type(e).__name__} {e}")
                results.append({"urId": tid, "error": f"{type(e).__name__}: {e}"})
    return results


def _save(records: list[dict], elapsed: float) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = OUT_DIR / f"sample_analysis_{ts}.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"results": records, "elapsed_sec": elapsed}, f, ensure_ascii=False, indent=2)
    return out_file


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "all":
        urids = [int(x) for x in sys.argv[1:]]
        existing = {}
    else:
        sample_file = Path(__file__).parent.parent / "data" / "sample_urids.json"
        with open(sample_file) as f:
            all_urids = json.load(f)["urids"]
        existing = _load_existing_results()
        urids = [u for u in all_urids if u not in existing]
        if not urids:
            print("所有样本均已分析完成，无需续跑。")
            sys.exit(0)
        print(f"已完成的样本: {len(existing)} 起，本次续跑: {len(urids)} 起")
        for u in urids:
            print(f"  待跑: {u}")

    logger.info(f"开始串行分析 {len(urids)} 起")
    start = time.time()
    records = asyncio.run(run_all(urids))
    elapsed = time.time() - start

    out_file = _save(records, elapsed)

    ok = sum(1 for r in records if not r.get("error"))
    failed = [r["urId"] for r in records if r.get("error")]
    no_rc = [r["urId"] for r in records if not r.get("error") and not r.get("root_causes")]
    print(f"\n本次完成 {len(records)} 起（成功 {ok}，失败 {len(failed)}），耗时 {elapsed:.0f} 秒")
    if no_rc:
        print(f"无根因(需关注): {no_rc}")
    if failed:
        print(f"失败单子: {failed}")
    print(f"结果已保存: {out_file}")
