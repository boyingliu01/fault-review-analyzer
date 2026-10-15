"""scripts/regenerate_improvements.py 行为契约测试。

锁定脚本 docstring 声明的 5 条契约：
1. 重算口径：improvements = regenerate_improvements(rec)，建议引用的
   根因 ⊆ 当前 cause_type 集合
2. 幂等：重算结果与现值 JSON 等价 → 跳过不写，重跑零变更
3. 备份：写回前先复制原文件到 improvements_regen_backup_<ts>/
4. 原子写：tmp + replace，无 *.json.tmp 残留
5. --dry-run：只输出差异摘要，不写任何文件（无备份目录、原文件不变）
"""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.regenerate_improvements import main
from src.analysis.improvement_recommender import regenerate_improvements


def _stale_rec(ur_id: int, cause_types: list[str]) -> dict[str, Any]:
    """构造脱节样例：结论已是新口径，improvements 仍是旧建议。"""
    return {
        "urId": ur_id,
        "root_causes": [{"cause_type": c, "status": "confirmed"} for c in cause_types],
        "improvements": [
            {
                "root_cause": "数据问题",
                "measure": "强化代码审查，引入静态代码分析工具",
                "acceptance_criteria": "静态扫描纳入CI",
                "expected_impact": "减少编码缺陷",
                "priority": "medium",
                "category": "代码类",
                "rule_ids": [],
            }
        ],
    }


def _write_progress(out_dir: Path, ur_id: int, rec: dict[str, Any]) -> Path:
    fp = out_dir / f"progress_{ur_id}.json"
    fp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return fp


def _run(monkeypatch: pytest.MonkeyPatch, out_dir: Path, *extra: str) -> str:
    monkeypatch.setattr(
        sys, "argv", ["regenerate_improvements.py", "--out-dir", str(out_dir), *extra]
    )
    assert main() == 0
    return "done"


class TestRegenerateImprovementsScript:
    """存量重算脚本契约测试套件。"""

    def test_regen_updates_stale_improvements(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """契约1：脱节单据被重算，建议根因 ⊆ 当前 cause_type，旧建议消失。"""
        fp = _write_progress(tmp_path, 11757373, _stale_rec(11757373, ["设计遗漏", "测试遗漏"]))

        _run(monkeypatch, tmp_path)
        out = capsys.readouterr().out

        after = json.loads(fp.read_text(encoding="utf-8"))
        assert after["improvements"] == regenerate_improvements(after)
        assert after["improvements"], "有可行动根因时不应为空"
        assert all(
            part in {"设计遗漏", "测试遗漏"}
            for i in after["improvements"]
            for part in str(i["root_cause"]).split("、")
        ), "建议引用的根因（合并文本按顿号拆分）必须 ⊆ 当前 cause_type 集合"
        assert all("数据问题" not in i["root_cause"] for i in after["improvements"]), (
            "旧建议引用的'数据问题'根因（已不在当前 cause_type）必须消失"
        )
        assert "更新 1" in out

    def test_idempotent_second_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """契约2：第二次运行零变更（跳过，文件内容不变）。"""
        fp = _write_progress(tmp_path, 1001, _stale_rec(1001, ["设计遗漏"]))

        _run(monkeypatch, tmp_path)
        first = fp.read_text(encoding="utf-8")
        capsys.readouterr()

        _run(monkeypatch, tmp_path)
        out = capsys.readouterr().out

        assert fp.read_text(encoding="utf-8") == first
        assert "无需变更 1" in out
        assert "更新 0" in out

    def test_backup_created_before_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """契约3：写回前原文件复制到 improvements_regen_backup_<ts>/。"""
        rec = _stale_rec(1002, ["设计遗漏"])
        _write_progress(tmp_path, 1002, rec)

        _run(monkeypatch, tmp_path)

        backups = list(tmp_path.glob("improvements_regen_backup_*/progress_1002.json"))
        assert len(backups) == 1
        backed = json.loads(backups[0].read_text(encoding="utf-8"))
        assert backed == rec, "备份内容必须是写回前的原文件"

    def test_dry_run_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """契约5：--dry-run 只输出差异，不写任何文件。"""
        rec = _stale_rec(1003, ["设计遗漏"])
        fp = _write_progress(tmp_path, 1003, rec)

        _run(monkeypatch, tmp_path, "--dry-run")
        out = capsys.readouterr().out

        assert json.loads(fp.read_text(encoding="utf-8")) == rec
        assert not list(tmp_path.glob("improvements_regen_backup_*"))
        assert not list(tmp_path.glob("*.json.tmp"))
        assert "dry-run，未写任何文件" in out
        assert "更新 1" in out, "差异摘要仍应展示待更新数"

    def test_atomic_write_no_tmp_leftover(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """契约4：原子写完成后无 *.json.tmp 残留。"""
        _write_progress(tmp_path, 1004, _stale_rec(1004, ["设计遗漏"]))

        _run(monkeypatch, tmp_path)

        assert not list(tmp_path.glob("*.json.tmp"))

    def test_cleared_when_all_insufficient(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """重算口径：全部根因为"证据不足" → improvements 置空（宁缺毋滥）。"""
        rec = _stale_rec(1005, [])
        rec["root_causes"] = [{"cause_type": "证据不足", "status": "confirmed"}]
        fp = _write_progress(tmp_path, 1005, rec)

        _run(monkeypatch, tmp_path)
        out = capsys.readouterr().out

        after = json.loads(fp.read_text(encoding="utf-8"))
        assert after["improvements"] == []
        assert "置空 1" in out

    def test_broken_file_not_blocking(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """单个坏文件不阻断批量：failed 计数，其余单据照常更新。"""
        (tmp_path / "progress_1006.json").write_text("{broken", encoding="utf-8")
        fp = _write_progress(tmp_path, 1007, _stale_rec(1007, ["设计遗漏"]))

        _run(monkeypatch, tmp_path)
        out = capsys.readouterr().out

        after = json.loads(fp.read_text(encoding="utf-8"))
        assert after["improvements"] == regenerate_improvements(after)
        assert "失败 1" in out
        assert "总计 2" in out

    def test_empty_dir_returns_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """目标目录无 progress_*.json → 返回错误码 1。"""
        monkeypatch.setattr(sys, "argv", ["regenerate_improvements.py", "--out-dir", str(tmp_path)])
        assert main() == 1
        assert "[error]" in capsys.readouterr().out
