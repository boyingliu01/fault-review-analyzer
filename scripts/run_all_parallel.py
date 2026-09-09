"""对全部泄漏缺陷并行批量跑程序分析（支持断点续跑 + 增量保存）。

利用 run_batch 的任务间并行机制（Semaphore + asyncio.gather）。
基于并发测试，官方 g-deepseek-v4-flash 并发 5 稳定且速度最优。

用法:
  python scripts/run_all_parallel.py all                # 跑全部 194 起（续跑跳过已完成）
  python scripts/run_all_parallel.py all --force        # 强制重跑（覆盖前自动备份 + 交互确认）
  python scripts/run_all_parallel.py all --force --yes  # 强制重跑并跳过确认（CI/无人值守）
  python scripts/run_all_parallel.py <urId> [urId]      # 只跑指定单子
输出: output/progress_<urId>.json（每起增量）+ output/all_analysis_<timestamp>.json
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer import AnalysisPipeline, PipelineConfig
from src.config.manager import ConfigManager
from src.utils import atomic_write_json

if TYPE_CHECKING:
    from src.analyzer.pipeline import PipelineResult

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "output"
ALL_URIDS_FILE = ROOT / "data" / "all_urids.json"
MAX_CONCURRENCY = 5  # 官方 g-deepseek-v4-flash 并发 5 稳定


def _load_existing() -> dict[int, dict]:
    """读取已有进度（增量文件 + 批量输出），返回 urId -> 记录。

    损坏文件（半截 JSON）不再被裸 ``except`` 静默吞掉当作「未完成」——显式捕获
    ``json.JSONDecodeError`` 并记录文件路径，避免损坏样本被无备份地重新入队覆盖
    （rank 2：持久化通道）。
    """
    merged: dict[int, dict] = {}
    for f in OUT_DIR.glob("progress_*.json"):
        try:
            with f.open(encoding="utf-8") as fh:
                rec = json.load(fh)
        except json.JSONDecodeError as e:
            logger.warning(f"进度文件损坏，已跳过（请检查/删除后重跑）: {f} ({e})")
            continue
        if not rec.get("error") and rec.get("root_causes"):
            merged[rec["urId"]] = rec
    for f in OUT_DIR.glob("all_analysis_*.json"):
        try:
            with f.open(encoding="utf-8") as fh:
                data = json.load(fh)
        except json.JSONDecodeError as e:
            logger.warning(f"批量输出文件损坏，已跳过: {f} ({e})")
            continue
        for rec in data.get("results", []):
            if not rec.get("error") and rec.get("root_causes"):
                merged[rec["urId"]] = rec
    return merged


def _save_progress(rec: dict) -> None:
    """每完成一个单子立即原子写增量文件，防中断留半截 JSON 丢进度（rank 2）。"""
    atomic_write_json(OUT_DIR / f"progress_{rec['urId']}.json", rec)


def _to_record(result: PipelineResult) -> dict:
    """把 PipelineResult 转为可序列化记录。"""
    task_data = result.task_data or {}
    return {
        "urId": result.task_id,
        "error": result.error,
        "processing_time": result.processing_time,
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "has_code_change": bool(
            task_data.get("development") and task_data.get("development", {}).get("commits")
        ),
        "labels": result.labels or [],
        "root_causes": result.root_causes or [],
        "violations": result.violations or [],
        "code_change_analysis": result.code_change_analysis or {},
        "improvements": result.improvements or [],
        "standard_matches": result.standard_matches or [],
        "image_evidence": result.image_evidence or "",
        "delphi_review": result.delphi_review,
        # conclusion_review 是已付费的 LLM 结论复审，无法从其他字段重建，必须落盘，
        # 否则 --force 重跑或续跑合并时永久丢失（rank 2：持久化通道）
        "conclusion_review": result.conclusion_review,
    }


async def run_all(urids: list[int]) -> list[dict]:
    """并行跑所有 urId，每完成一个增量保存。"""
    config_manager = ConfigManager()

    pipeline_config = PipelineConfig(
        use_cache=True,
        use_llm=True,
        generate_labels=True,
        analyze_root_cause=True,
        analyze_root_cause_deep=False,
        check_rules=True,
        match_standards=True,
        generate_report=False,
        max_concurrency=MAX_CONCURRENCY,
    )

    pipeline = AnalysisPipeline(config_manager, pipeline_config)
    async with pipeline:
        semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
        completed: list[dict] = []

        async def run_one(tid: int) -> None:
            async with semaphore:
                logger.info(f"分析 urId={tid}")
                try:
                    result = await pipeline.run_single(tid)
                    rec = _to_record(result)
                    _save_progress(rec)
                    completed.append(rec)
                    logger.info(
                        f"  urId={tid} 完成: 根因{len(rec['root_causes'])} 违规{len(rec['violations'])} "
                        f"改进{len(rec['improvements'])} 耗时{rec['processing_time']:.0f}s"
                    )
                except Exception as e:
                    logger.error(f"urId={tid} 异常: {type(e).__name__} {e}")
                    completed.append({"urId": tid, "error": f"{type(e).__name__}: {e}"})

        await asyncio.gather(*[run_one(tid) for tid in urids])

    return completed


def _save_batch(records: list[dict], elapsed: float) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = OUT_DIR / f"all_analysis_{ts}.json"
    with out_file.open("w", encoding="utf-8") as f:
        json.dump({"results": records, "elapsed_sec": elapsed}, f, ensure_ascii=False, indent=2)
    _append_batch_index(records, out_file, ts)
    return out_file


def _append_batch_index(records: list[dict], source_file: Path, ts: str) -> None:
    """把本次运行追加到 output/batches.json（原子写 + 按 batch_id 去重）。

    批次记录含：batch_id、name、created_at、source、urids、count。
    """
    urids = [r["urId"] for r in records if not r.get("error") and r.get("root_causes")]
    if not urids:
        return
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    batch: dict[str, Any] = {
        "batch_id": f"batch-{ts}",
        "name": f"分析批次 {created_at}",
        "created_at": created_at,
        "source": source_file.name,
        "urids": urids,
        "count": len(urids),
    }
    # 读现有 batches.json（损坏则忽略，重新建）
    batches_file = OUT_DIR / "batches.json"
    batches: list[dict] = []
    if batches_file.exists():
        try:
            batches = json.loads(batches_file.read_text(encoding="utf-8")).get("batches", [])
        except Exception:
            batches = []
    # 按 batch_id 去重（保留最新）
    dedup: dict[str, dict] = {b["batch_id"]: b for b in batches}
    dedup[batch["batch_id"]] = batch
    # 原子写
    atomic_write_json(batches_file, {"batches": list(dedup.values())})


def _backup_existing_progress() -> Path | None:
    """--force 重跑前，把既有 progress_*.json 整体备份到带时间戳的目录。

    强制重跑会用新结果覆盖既有增量文件；conclusion_review 等已付费 LLM 结论无法
    从别处重建，覆盖前必须留可恢复副本（rank 2：持久化通道）。无既有文件时返回 None。
    """
    existing_files = list(OUT_DIR.glob("progress_*.json"))
    if not existing_files:
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = OUT_DIR / f"progress_force_backup_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for f in existing_files:
        shutil.copyfile(f, backup_dir / f.name)
    return backup_dir


def _confirm_force(n_existing: int, assume_yes: bool) -> bool:
    """--force 覆盖前的交互确认；``--yes`` 跳过确认直接放行。

    非交互环境（EOFError）视为拒绝，避免脚本被误触发时静默覆盖既有进度。
    """
    if assume_yes:
        return True
    print(
        f"\n[强制重跑] 将覆盖 {n_existing} 个既有 progress 文件（已自动备份）。"
        "此操作会用新结果替换已付费的 LLM 分析结论。"
    )
    try:
        answer = input("确认继续？输入 yes 继续，其他任意键取消: ").strip().lower()
    except EOFError:
        return False
    return answer == "yes"


def _load_all_urids(data_file: Path) -> list[int]:
    """读取 data/all_urids.json 的 urids 清单（fresh clone 守卫，rank 4）。

    文件缺失、不可解析或 urids 为空时打印明确原因并以非零退出码终止——避免裸
    ``open()`` 抛 FileNotFoundError 让 fresh clone「必崩」，或空清单让批量静默空转
    被 CI/agent 读作成功。清单由 fetch 流程生成，可参考 data/all_urids.json.example。
    """
    if not data_file.exists():
        print(
            f"[错误] 未找到输入清单 {data_file}。\n"
            '该清单由数据获取流程生成，形如 {"urids": [12345, 67890]}。'
            "请先运行 fetch 拉取故障数据，或参考 sample_data/all_urids.json 自建"
            "（见 README『首次运行前置步骤』）。",
            file=sys.stderr,
        )
        raise SystemExit(1)
    try:
        raw = json.loads(data_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"[错误] 输入清单 {data_file} 解析失败: {type(e).__name__} {e}", file=sys.stderr)
        raise SystemExit(1) from None
    urids = [int(u) for u in raw.get("urids", [])]
    if not urids:
        print(f"[错误] 输入清单 {data_file} 的 urids 为空，无可分析单据。", file=sys.stderr)
        raise SystemExit(1)
    return urids


def main() -> int:
    """CLI 入口：解析续跑/强制/指定单模式，跑批并按结果返回退出码（rank 4）。"""
    argv = sys.argv[1:]
    force_mode = "--force" in argv
    assume_yes = "--yes" in argv
    args = [a for a in argv if a not in ("--force", "--yes")]
    if args and args[0] != "all":
        urids = [int(x) for x in args]
        existing: dict[int, dict] = {}
    elif force_mode:
        # 强制重跑：忽略既有进度，全量重新分析（用于 prompt/模型变更后更新全部结论）
        urids = _load_all_urids(ALL_URIDS_FILE)
        # 覆盖前备份 + 确认（rank 2）：既有 progress 含无法重建的已付费 LLM 结论
        n_existing = len(list(OUT_DIR.glob("progress_*.json")))
        if n_existing and not _confirm_force(n_existing, assume_yes):
            print("已取消强制重跑（未确认）。既有进度未改动。")
            return 0
        backup_dir = _backup_existing_progress()
        if backup_dir:
            print(f"既有进度已备份: {backup_dir}")
        existing = {}
        print(f"强制重跑模式: 全部 {len(urids)} 起重新分析")
    else:
        all_urids = _load_all_urids(ALL_URIDS_FILE)
        existing = _load_existing()
        urids = [u for u in all_urids if u not in existing]
        if not urids:
            print("全部样本均已分析完成，无需续跑。")
            return 0
        print(f"已完成: {len(existing)} 起，本次续跑: {len(urids)} 起")

    logger.info(f"开始并行分析 {len(urids)} 起，并发 {MAX_CONCURRENCY}")
    start = time.time()
    records = asyncio.run(run_all(urids))
    elapsed = time.time() - start

    out_file = _save_batch(records, elapsed)

    ok = sum(1 for r in records if not r.get("error"))
    failed = [r["urId"] for r in records if r.get("error")]
    no_rc = [r["urId"] for r in records if not r.get("error") and not r.get("root_causes")]
    print(f"\n本次完成 {len(records)} 起（成功 {ok}，失败 {len(failed)}），耗时 {elapsed:.0f} 秒")
    if no_rc:
        print(f"无根因(需关注): {no_rc}")
    if failed:
        print(f"失败单子: {failed}")
    print(f"结果已保存: {out_file}")

    # 退出码（rank 4）：failed>0 → 非零，避免 CI/agent 把部分失败读作成功。
    if failed:
        print(
            f"[错误] {len(failed)} 起分析失败（详见上方失败单子），退出码非零以显式暴露。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
