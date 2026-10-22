"""批量重审复盘结论（结论域 Delphi 多专家复审，sprint-20260902-77 SLICE-5）。

对 output/progress_*.json 中含复盘结论（root_causes）的单据执行结论域
Delphi 复审（双模型交叉专家），共识撤销的结论移出主列表并记入
conclusion_review.revoked 审计；全单撤销标记 pending_rebuild 待人工重建。

行为契约（tests/scripts/test_rerun_conclusions.py 锁定）：
1. 幂等续跑：已含 conclusion_review.reviewed_at 的单据跳过（中断重跑
   不重复消费 LLM）；--force 强制重审（人工终裁 manual_review 迁移保留）
2. 字段保护：读-改-写仅触 root_causes / conclusion_review / improvements
   三个键——improvements 随新结论重算（本地规则映射，无 LLM 调用），
   避免复审撤销后建议引用已撤销根因的脱节残留；violations/delphi_review
   等其他字段零污染
3. 失败清单：任务数据不可得 → failed 口径，原文件不被改动
4. 备份：写回前先复制原文件到 conclusions_rerun_backup_<ts>/
5. INV-4 灰度：编程传参 ConclusionReviewConfig(enabled=True)，
   不落 config.yaml（yaml 的 conclusion_review.enabled 保持 false）

用法:
    python scripts/rerun_conclusions.py              # 仅缓存，miss 入失败清单
    python scripts/rerun_conclusions.py --fetch-api  # 缓存 miss 时 API 重拉
    python scripts/rerun_conclusions.py --force      # 强制重审已复审单据
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analysis.improvement_recommender import regenerate_improvements
from src.analyzer.review import (
    FAILURE_REASON_PREFIXES,
    ConclusionReviewer,
    apply_conclusion_review,
    build_conclusion_fault_info,
)
from src.config.manager import ConfigManager
from src.config.models import ConclusionReviewConfig
from src.utils import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "output"
CACHE_DB = ROOT / "data" / "cache" / "cache.db"

TaskLoader = Callable[[int], Awaitable[dict[str, Any] | None]]


def load_task_from_cache(task_id: int, cache_db: Path = CACHE_DB) -> dict[str, Any] | None:
    """从本地缓存读任务数据（与 rerun_violations 同一数据源）。"""
    import sqlite3

    if not cache_db.exists():
        return None
    conn = sqlite3.connect(cache_db)
    try:
        row = conn.execute("SELECT data FROM cache WHERE task_id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


def _cache_only_loader(cache_db: Path) -> TaskLoader:
    """默认 loader：仅查缓存（miss 由调用方记入失败清单）。"""

    async def loader(task_id: int) -> dict[str, Any] | None:
        return load_task_from_cache(task_id, cache_db)

    return loader


def _fetch_api_loader(api_config: Any, cache_db: Path) -> TaskLoader:
    """构造缓存 miss 时 API 重拉 loader（--fetch-api 模式）。"""
    from src.api.client import APIClient

    async def loader(task_id: int) -> dict[str, Any] | None:
        try:
            data = load_task_from_cache(task_id, cache_db)
            if data is not None:
                return data
            client = APIClient(
                base_url=api_config.base_url,
                api_key=api_config.api_key,
                timeout=api_config.timeout,
                retry=api_config.retry,
            )
            try:
                task = await client.get_task(task_id)
            finally:
                await client.close()
            return task.model_dump(mode="json")
        except Exception as e:  # noqa: BLE001 单据拉取失败不阻断批量流程
            print(f"[{task_id}] 缓存与 API 均无数据: {type(e).__name__} {e}")
            return None

    return loader


def build_fault_info(task_data: dict[str, Any], image_evidence: str = "") -> dict[str, Any]:
    """构建结论域复审上下文（委托 review 子系统单一入口，杜绝与 pipeline 分叉）。

    组装逻辑已上提到 src.analyzer.review.material.build_conclusion_fault_info，
    pipeline 结论域与本脚本共用同一实现：code_snippet 含新增行（修复后）+ 删除行
    （修复前代码），image_evidence（progress 顶层截图 OCR）透传为辅助证据。引入
    单号非必填、修复前代码缺失属常态，按故障单自身信息复盘。保留本薄封装是为
    兼容既有调用点与测试（tests/scripts/test_rerun_conclusions.py）。
    """
    return build_conclusion_fault_info(task_data, image_evidence)


def _all_opinions_failed(opinions: list[dict[str, Any]]) -> bool:
    """每条意见都是兜底前缀（全专家连续失败）。"""
    return all(str(op.get("reason", "")).startswith(FAILURE_REASON_PREFIXES) for op in opinions)


def _mark_reviewer_error(review: dict[str, Any]) -> None:
    """全专家连续失败（opinions 全为兜底前缀 reason）→ 可观测标注。"""
    opinions = [op for item in review.get("items", []) for op in item.get("opinions", [])]
    if opinions and _all_opinions_failed(opinions):
        review["reviewer_error"] = True


def _read_progress(fp: Path) -> dict[str, Any] | None:
    """读 progress 记录；损坏返回 None。"""
    try:
        data: dict[str, Any] = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 损坏文件不阻断批量流程
        print(f"[{fp.name}] 解析失败，记入失败清单")
        return None
    return data


def _urid_of(fp: Path, rec: dict[str, Any]) -> int | None:
    """取数字 urId；缺失或非数字返回 None（调用方记入失败清单）。"""
    raw_urid = rec.get("urId")
    if not raw_urid:
        print(f"[{fp.name}] 缺 urId，记入失败清单")
        return None
    try:
        return int(raw_urid)
    except (TypeError, ValueError):
        print(f"[{fp.name}] urId 非数字: {raw_urid!r}，记入失败清单")
        return None


def _should_skip(rec: dict[str, Any], old_review: dict[str, Any], force: bool) -> bool:
    """幂等续跑 + 空结论单判定：已复审且非强制 → 跳过。

    全专家失败单据（reviewer_error）不固化，续跑自动重试。
    """
    already_reviewed = (
        old_review.get("reviewed_at") and not old_review.get("reviewer_error") and not force
    )
    # 空结论单无复审候选（pending_rebuild 待人工重建后再审）
    return bool(already_reviewed) or not rec.get("root_causes")


def _merge_review(
    review: dict[str, Any], kept: list[Any], revoked: list[Any], old_review: dict[str, Any]
) -> None:
    """把审阅结果并进 review 记录（撤销清单 / 待重建 / 人工终裁保留 / 失败标注）。"""
    review["revoked"] = revoked
    if not kept:
        review["conclusion_status"] = "pending_rebuild"
    if old_review.get("manual_review"):
        # 人工终裁叠加：重审迁移保留（人工结论不丢）
        review["manual_review"] = old_review["manual_review"]
    _mark_reviewer_error(review)


def _write_back(fp: Path, rec: dict[str, Any], kept: list[Any], review: dict[str, Any]) -> None:
    """字段保护式写回：仅触 root_causes / conclusion_review / improvements 三键。

    （improvements 随新结论重算，防止建议引用已撤销根因）
    """
    rec["root_causes"] = kept
    rec["conclusion_review"] = review
    rec["improvements"] = regenerate_improvements(rec)
    atomic_write_json(fp, rec)  # 原子写：中断不留半截 JSON


async def _review_one(
    fp: Path,
    rec: dict[str, Any],
    urid: int,
    old_review: dict[str, Any],
    reviewer: Any,
    task_loader: TaskLoader,
    backup_dir: Path,
) -> str:
    """审阅单张单并写回，返回去向：`completed` / `failed`。"""
    try:
        task_data = await task_loader(urid)
        if task_data is None:
            print(f"[{urid}] 任务数据不可得（缓存/loader 均无），保留原值")
            return "failed"

        shutil.copyfile(fp, backup_dir / fp.name)

        # 截图 OCR（image_evidence）为故障单自身信息，透传给复审器
        fault_info = build_fault_info(task_data, rec.get("image_evidence", "") or "")
        review = await reviewer.review(fault_info, rec["root_causes"])
        kept, revoked = apply_conclusion_review(rec["root_causes"], review)
        _merge_review(review, kept, revoked, old_review)
        _write_back(fp, rec, kept, review)
        print(
            f"[{urid}] 完成: 保留 {len(kept)} 条，撤销 {len(revoked)} 条"
            + ("（全撤，待人工重建）" if not kept else "")
        )
        return "completed"
    except Exception as e:  # noqa: BLE001 单据失败不阻断批量流程
        print(f"[{urid}] 失败: {type(e).__name__} {e}")
        return "failed"


async def _process_progress(
    fp: Path,
    stats: dict[str, list[int]],
    reviewer: Any,
    task_loader: TaskLoader,
    force: bool,
    backup_dir: Path,
) -> None:
    """处理单个 progress 文件，把结果记入三口径统计。"""
    rec = _read_progress(fp)
    if rec is None:
        stats["failed"].append(-1)
        return
    urid = _urid_of(fp, rec)
    if urid is None:
        stats["failed"].append(-1)
        return

    old_review = rec.get("conclusion_review") or {}
    if _should_skip(rec, old_review, force):
        stats["skipped"].append(urid)
        return

    outcome = await _review_one(fp, rec, urid, old_review, reviewer, task_loader, backup_dir)
    stats[outcome].append(urid)


async def run_conclusion_review(
    out_dir: Path,
    reviewer: Any,
    task_loader: TaskLoader,
    force: bool = False,
) -> dict[str, list[int]]:
    """批量重审 progress 中的复盘结论（幂等续跑 + 字段保护 + 失败清单）。

    Returns:
        三口径统计 {"completed": [...], "skipped": [...], "failed": [...]}（urId）。
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = out_dir / f"conclusions_rerun_backup_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, list[int]] = {"completed": [], "skipped": [], "failed": []}

    for fp in sorted(out_dir.glob("progress_*.json")):
        await _process_progress(fp, stats, reviewer, task_loader, force, backup_dir)

    return stats


async def _amain(args: argparse.Namespace) -> int:
    config = ConfigManager().get_config()
    # INV-4 灰度：编程传参显式启用，不落 config.yaml（yaml 保持 enabled: false）
    conclusion_cfg = ConclusionReviewConfig(enabled=True)
    reviewer = ConclusionReviewer(config.llm, conclusion_cfg)
    loader: TaskLoader = (
        _fetch_api_loader(config.api, args.cache_db)
        if args.fetch_api
        else _cache_only_loader(args.cache_db)
    )
    stats = await run_conclusion_review(args.out_dir, reviewer, loader, force=args.force)

    print(f"\n完成 {len(stats['completed'])} 单: {stats['completed']}")
    print(f"跳过 {len(stats['skipped'])} 单（已复审/无结论）: {stats['skipped']}")
    print(f"失败 {len(stats['failed'])} 单: {stats['failed']}")
    print("备份与审计: output/conclusions_rerun_backup_*/ 与各 progress 的 conclusion_review")

    # 退出码（rank 4）：无输入 / 有失败 → 非零，避免 CI/agent 把空转或部分失败读作成功。
    if not any(args.out_dir.glob("progress_*.json")):
        print(
            f"[错误] {args.out_dir} 下无 progress_*.json，无可复审单据。"
            "请先运行 fetch/分析流程生成数据（见 README『首次运行前置步骤』）。",
            file=sys.stderr,
        )
        return 1
    if stats["failed"]:
        print(
            f"[错误] {len(stats['failed'])} 单失败（任务数据不可得/解析异常），退出码非零以显式"
            "暴露。cache-only 模式下请确认 --cache-db 存在且含这些任务，或用 --fetch-api 重拉。",
            file=sys.stderr,
        )
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="批量重审复盘结论（结论域 Delphi 复审）")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR, help="progress_*.json 所在目录")
    parser.add_argument("--cache-db", type=Path, default=CACHE_DB, help="任务缓存 sqlite 路径")
    parser.add_argument(
        "--fetch-api", action="store_true", help="缓存 miss 时通过 API 重拉任务数据"
    )
    parser.add_argument("--force", action="store_true", help="强制重审已复审单据（人工终裁保留）")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
