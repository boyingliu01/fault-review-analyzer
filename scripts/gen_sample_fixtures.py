"""生成 fresh-clone 冒烟用的脱敏小样本 fixture（rank 4：可复现的入库样本）。

产出到 sample_data/（默认）：
  - output/progress_<urId>.json × N   批量脚本读取的存量结论样本
  - cache.db                          任务缓存样本（与 progress 一一对应）
  - all_urids.json                    run_all_parallel 的输入清单样本

数据全为合成（假 urId 900001+、通用标题/描述/diff），不含任何生产故障、客户名
或真实任务号——可安全入库，供接收方在无生产数据时冒烟验证脚本链路是否跑通。
生成脚本本身即 fixture 的可复现来源：重跑覆盖、幂等，杜绝「样本从哪来」成谜。

用法:
    python scripts/gen_sample_fixtures.py                     # 生成到 sample_data/
    python scripts/gen_sample_fixtures.py --out <dir>         # 指定输出根目录
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.cache import CacheManager

ROOT = Path(__file__).resolve().parent.parent

# 合成样本规格：假 urId + 通用故障描述，零生产/客户信息。
# 900001 与 900002 内容一致，构造一对「重复单」以便冒烟 align 的复用识别路径。
_SAMPLE_SPECS: list[dict[str, Any]] = [
    {
        "urId": 900001,
        "title": "示例：订单导出功能全量加载超时",
        "description": "导出订单时一次性加载全部数据，数据量增大后接口超时。",
        "diff": (
            "@@ -10,7 +10,9 @@\n"
            "-        List<Order> all = orderDao.findAll();\n"
            "+        Page<Order> page = orderDao.findPage(pageable);\n"
            "+        // 分页导出，避免全量加载"
        ),
        "cause": "全量查询未分页，大数据量下 DB 与内存压力过高导致超时",
    },
    {
        "urId": 900002,
        "title": "示例：订单导出功能全量加载超时",
        "description": "导出订单时一次性加载全部数据，数据量增大后接口超时。",
        "diff": (
            "@@ -10,7 +10,9 @@\n"
            "-        List<Order> all = orderDao.findAll();\n"
            "+        Page<Order> page = orderDao.findPage(pageable);\n"
            "+        // 分页导出，避免全量加载"
        ),
        "cause": "全量查询未分页，大数据量下 DB 与内存压力过高导致超时",
    },
    {
        "urId": 900003,
        "title": "示例：登录页弱网偶发白屏",
        "description": "弱网下登录页静态资源加载失败，缺少兜底渲染导致白屏。",
        "diff": (
            "@@ -3,4 +3,7 @@\n"
            "+        if (!resourcesLoaded) {\n"
            "+            renderFallback();\n"
            "+        }"
        ),
        "cause": "前端资源加载失败缺少兜底渲染，弱网下白屏",
    },
]

# 10 年 TTL：样本长期「未过期」，CacheManager.get_task 与脚本裸 SELECT 均命中。
_SAMPLE_TTL_SEC = 10 * 365 * 86400


def _build_task(spec: dict[str, Any]) -> dict[str, Any]:
    """合成 cache 任务数据（字段对齐 candidate_from_task 的消费口径）。

    ⚠️ commits 必须同时满足 `CommitInfo` 的必填三件（commit_id / message / time）：
    本库过去只写 `diff`，align 脚本裸 SELECT 能用，但任何经 `TaskInfo(**cached)`
    的读取（分析链路、`fault-review` 的离线冒烟）都会在 pydantic 校验上炸，
    于是"无凭据也能验证安装"这条路径一直是断的。由
    tests/test_review_entry.py::TestOfflineSmokeFixture 锁住。
    """
    return {
        "task_id": spec["urId"],
        "title": spec["title"],
        "description": spec["description"],
        "create_time": "2026-01-01 10:00:00",
        "development": {
            "commits": [
                {
                    "commit_id": f"sample{spec['urId']}0001",
                    "message": f"示例提交：{spec['title']}",
                    "author": "sample-fixture",
                    "time": "2026-01-01T09:00:00",
                    "changes": ["src/example/OrderExportService.java"],
                    "diff": spec["diff"],
                }
            ]
        },
        "related_task_nos": [],
    }


def _build_progress(spec: dict[str, Any]) -> dict[str, Any]:
    """合成 progress 记录（字段对齐 run_all_parallel._to_record 落盘 schema）。"""
    return {
        "urId": spec["urId"],
        "error": "",
        "processing_time": 12.0,
        "title": spec["title"],
        "description": spec["description"],
        "has_code_change": True,
        "labels": [{"name": "性能", "category": "示例"}],
        "root_causes": [{"cause_type": "设计缺陷", "description": spec["cause"]}],
        "violations": [],
        "code_change_analysis": {"summary": "示例代码变更分析"},
        "improvements": [{"suggestion": "示例改进建议：增加分页与兜底"}],
        "standard_matches": [],
        "image_evidence": "",
        "delphi_review": None,
        "conclusion_review": {
            "reviewed_at": "2026-01-01T10:00:00",
            "items": [{"verdict": "confirmed", "reason": "示例复审结论"}],
            "revoked": [],
        },
    }


def _sidecars(cache_db: Path) -> list[Path]:
    """SQLite 的 -wal / -shm 边车文件路径。"""
    return [cache_db.parent / f"{cache_db.name}-wal", cache_db.parent / f"{cache_db.name}-shm"]


def _unlink_if_exists(paths: list[Path]) -> None:
    """存在就删（不存在时静默跳过）。"""
    for p in paths:
        if p.exists():
            p.unlink()


def _remove_db_and_sidecars(cache_db: Path) -> None:
    """删除旧库及 WAL 边车（-wal/-shm），保证幂等重生成为单文件库。"""
    _unlink_if_exists([cache_db] + _sidecars(cache_db))


def generate(out_root: Path, specs: list[dict[str, Any]]) -> dict[str, Any]:
    """生成 progress_*.json + cache.db + all_urids.json 到 out_root，返回摘要。"""
    out_dir = out_root / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    for spec in specs:
        rec = _build_progress(spec)
        fp = out_dir / f"progress_{spec['urId']}.json"
        fp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")

    cache_db = out_root / "cache.db"
    _remove_db_and_sidecars(cache_db)
    # 用生产同款 CacheManager 建库，schema（cache 表 + idx_expires_at）与真实库一致
    with CacheManager(db_path=cache_db, ttl=_SAMPLE_TTL_SEC) as cm:
        for spec in specs:
            cm.save_task(spec["urId"], _build_task(spec))
    # 关闭后一般已 checkpoint，仍显式清理边车，避免把 -wal/-shm 误入库
    _unlink_if_exists(_sidecars(cache_db))
    # ⚠️ journal_mode 是**持久属性**：CacheManager 建库必为 WAL，不清掉的话，
    # 之后任何打开（包括 tests/test_review_entry.py 的 mode=ro 只读）都会再生
    # -shm/-wal 边车，把 sample_data 弄脏。样本库转回 DELETE 模式，回归单文件库。
    with contextlib.closing(sqlite3.connect(cache_db)) as conn:
        conn.execute("PRAGMA journal_mode=delete")
    assert not (out_root / "cache.db-wal").exists(), "WAL 模式未转换干净"

    urids = [int(s["urId"]) for s in specs]
    (out_root / "all_urids.json").write_text(
        json.dumps({"urids": urids}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"count": len(specs), "out_root": out_root, "urids": urids}


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 fresh-clone 脱敏小样本 fixture")
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "sample_data",
        help="fixture 输出根目录（默认 <repo>/sample_data）",
    )
    args = parser.parse_args()

    result = generate(args.out, _SAMPLE_SPECS)
    root = result["out_root"]
    print(f"已生成 {result['count']} 个脱敏合成样本 fixture 到 {root}")
    print(f"  - output/progress_*.json × {result['count']}（含一对重复单 900001/900002）")
    print("  - cache.db（合成任务缓存，10 年 TTL，schema 同生产）")
    print(f"  - all_urids.json（urids={result['urids']}）")
    print("\n离线冒烟（无需 API key，验证脚本链路）:")
    print(
        "  python scripts/align_duplicate_conclusions.py "
        f"--out-dir {root / 'output'} --cache-db {root / 'cache.db'} --dry-run"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
