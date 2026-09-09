"""run_all_parallel.py 持久化通道不变量锁定（rank 2：修复破损的持久化通道）。

背景：批量脚本此前把 progress 用裸 ``open("w") + json.dump`` 落盘，``_load_existing``
用裸 ``except`` 吞掉损坏文件，``_to_record`` 漏掉 conclusion_review，``--force``
无备份无确认直接覆盖。任一环节都会让已付费的 LLM 复审结论静默丢失。本测试锁定修复后
的关键契约：
- ``_to_record`` 落盘 conclusion_review（无法从别处重建）
- ``_load_existing`` 显式跳过损坏 JSON，不误当作「未完成」
- ``_save_progress`` 原子写（无 .tmp 残留）
- ``--force`` 覆盖前备份 + 交互确认（--yes 跳过、EOF 拒绝）
"""

import json
from pathlib import Path

from scripts import run_all_parallel
from src.analyzer.pipeline import PipelineResult


class TestToRecord:
    def test_includes_conclusion_review(self) -> None:
        """conclusion_review 必须落盘——已付费 LLM 结论复审无法从其他字段重建。"""
        result = PipelineResult(
            task_id=1001,
            task_data={
                "title": "订单导出失败",
                "description": "全量加载超时",
                "development": {"commits": [{"diff": "@@ +1 @@\n+x"}]},
            },
            root_causes=[{"cause_type": "设计缺陷"}],
            conclusion_review={"reviewed_at": "t0", "items": [{"verdict": "confirmed"}]},
            delphi_review={"reviewed_at": "t0"},
            image_evidence="截图 OCR 文本",
        )

        rec = run_all_parallel._to_record(result)

        assert rec["conclusion_review"] == {
            "reviewed_at": "t0",
            "items": [{"verdict": "confirmed"}],
        }
        assert rec["urId"] == 1001
        assert rec["image_evidence"] == "截图 OCR 文本"
        assert rec["delphi_review"] == {"reviewed_at": "t0"}
        assert rec["has_code_change"] is True

    def test_conclusion_review_key_present_when_none(self) -> None:
        """即使无结论复审，键也存在（值 None），保证记录 schema 稳定。"""
        rec = run_all_parallel._to_record(PipelineResult(task_id=1002))

        assert "conclusion_review" in rec
        assert rec["conclusion_review"] is None
        assert rec["has_code_change"] is False


class TestLoadExisting:
    def test_skips_corrupt_keeps_valid(self, tmp_path: Path, monkeypatch) -> None:
        """损坏 JSON 被显式跳过，不误当作「未完成」重新入队；有效记录照常合并。"""
        monkeypatch.setattr(run_all_parallel, "OUT_DIR", tmp_path)
        (tmp_path / "progress_1.json").write_text(
            json.dumps({"urId": 1, "root_causes": [{"x": 1}], "error": ""}), encoding="utf-8"
        )
        # 半截 JSON（模拟中断残留）
        (tmp_path / "progress_2.json").write_text('{"urId": 2, "root_cau', encoding="utf-8")

        merged = run_all_parallel._load_existing()

        assert 1 in merged
        assert 2 not in merged

    def test_merges_batch_output(self, tmp_path: Path, monkeypatch) -> None:
        """all_analysis_*.json 内的有效结果也被合并。"""
        monkeypatch.setattr(run_all_parallel, "OUT_DIR", tmp_path)
        (tmp_path / "all_analysis_20260101.json").write_text(
            json.dumps({"results": [{"urId": 7, "root_causes": [{"y": 2}], "error": ""}]}),
            encoding="utf-8",
        )

        merged = run_all_parallel._load_existing()

        assert 7 in merged


class TestSaveProgress:
    def test_writes_atomically_no_tmp_left(self, tmp_path: Path, monkeypatch) -> None:
        """增量落盘为完整 JSON 且不残留 .tmp。"""
        monkeypatch.setattr(run_all_parallel, "OUT_DIR", tmp_path)
        rec = {"urId": 42, "root_causes": [{"a": 1}], "conclusion_review": {"items": []}}

        run_all_parallel._save_progress(rec)

        target = tmp_path / "progress_42.json"
        assert json.loads(target.read_text(encoding="utf-8")) == rec
        assert not (tmp_path / "progress_42.json.tmp").exists()


class TestBackupExistingProgress:
    def test_copies_existing_files(self, tmp_path: Path, monkeypatch) -> None:
        """--force 前既有 progress 整体备份到带时间戳目录。"""
        monkeypatch.setattr(run_all_parallel, "OUT_DIR", tmp_path)
        (tmp_path / "progress_1.json").write_text(json.dumps({"urId": 1}), encoding="utf-8")

        backup_dir = run_all_parallel._backup_existing_progress()

        assert backup_dir is not None
        assert (backup_dir / "progress_1.json").exists()

    def test_returns_none_when_no_existing(self, tmp_path: Path, monkeypatch) -> None:
        """无既有文件时返回 None（不创建空备份目录）。"""
        monkeypatch.setattr(run_all_parallel, "OUT_DIR", tmp_path)

        assert run_all_parallel._backup_existing_progress() is None


class TestConfirmForce:
    def test_yes_flag_skips_prompt(self, monkeypatch) -> None:
        """--yes 直接放行，不触发 input。"""

        def _boom(*args, **kwargs):  # pragma: no cover - 不应被调用
            raise AssertionError("assume_yes 时不应调用 input")

        monkeypatch.setattr("builtins.input", _boom)

        assert run_all_parallel._confirm_force(5, assume_yes=True) is True

    def test_eof_returns_false(self, monkeypatch) -> None:
        """非交互环境（EOFError）视为拒绝，避免误触发静默覆盖。"""

        def _eof(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", _eof)

        assert run_all_parallel._confirm_force(5, assume_yes=False) is False

    def test_yes_answer_confirms(self, monkeypatch) -> None:
        monkeypatch.setattr("builtins.input", lambda *_: "YES")

        assert run_all_parallel._confirm_force(5, assume_yes=False) is True

    def test_other_answer_cancels(self, monkeypatch) -> None:
        monkeypatch.setattr("builtins.input", lambda *_: "no")

        assert run_all_parallel._confirm_force(5, assume_yes=False) is False
