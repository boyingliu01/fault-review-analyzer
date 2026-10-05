"""atomic_write_json 单元测试（rank 2：修复破损的持久化通道）。

背景：批量脚本此前对 progress_*.json 用裸 ``open("w") + json.dump``，既无临时
文件 + 原子替换，也无写前备份。一次中断/磁盘满会留下半截 JSON，续跑时被静默当作
「未完成」重新入队并覆盖——已付费的 LLM 复审结论永久丢失。本测试锁定原子写助手的
关键契约：round-trip 正确、自动建父目录、保留中文、无 .tmp 残留、可选写前备份。
"""

import json
from pathlib import Path

from src.utils.atomic_io import atomic_write_json


class TestAtomicWriteJson:
    def test_roundtrip_writes_valid_json(self, tmp_path: Path) -> None:
        """写入后可原样读回（round-trip）。"""
        target = tmp_path / "progress_1.json"
        obj = {"urId": 1, "root_causes": ["rc"], "ok": True}

        returned = atomic_write_json(target, obj)

        assert returned == target
        assert json.loads(target.read_text(encoding="utf-8")) == obj

    def test_creates_missing_parent_dirs(self, tmp_path: Path) -> None:
        """父目录不存在时自动创建。"""
        target = tmp_path / "nested" / "deep" / "progress_2.json"

        atomic_write_json(target, {"urId": 2})

        assert target.exists()
        assert json.loads(target.read_text(encoding="utf-8")) == {"urId": 2}

    def test_preserves_chinese_characters(self, tmp_path: Path) -> None:
        """ensure_ascii=False：中文不被转义为 \\uXXXX。"""
        target = tmp_path / "progress_3.json"

        atomic_write_json(target, {"title": "空指针异常"})

        raw = target.read_text(encoding="utf-8")
        assert "空指针异常" in raw
        assert "\\u" not in raw

    def test_no_tmp_file_left_behind(self, tmp_path: Path) -> None:
        """成功写入后不残留 .tmp 临时文件。"""
        target = tmp_path / "progress_4.json"

        atomic_write_json(target, {"urId": 4})

        assert not (tmp_path / "progress_4.json.tmp").exists()
        assert list(tmp_path.glob("*.tmp")) == []

    def test_overwrites_existing_content(self, tmp_path: Path) -> None:
        """目标已存在时用新内容完整覆盖。"""
        target = tmp_path / "progress_5.json"
        target.write_text(json.dumps({"urId": 5, "stage": "old"}), encoding="utf-8")

        atomic_write_json(target, {"urId": 5, "stage": "new"})

        assert json.loads(target.read_text(encoding="utf-8")) == {"urId": 5, "stage": "new"}

    def test_indent_parameter_respected(self, tmp_path: Path) -> None:
        """indent 参数生效（默认 2，与既有 progress 格式一致）。"""
        target = tmp_path / "progress_6.json"

        atomic_write_json(target, {"a": 1, "b": 2}, indent=4)

        raw = target.read_text(encoding="utf-8")
        assert '\n    "a": 1' in raw

    def test_indent_none_writes_single_line(self, tmp_path: Path) -> None:
        """`indent=None` ⇒ 紧凑单行（#60 为 embedding 缓存开的口子）。

        为什么值得写进签名而不只让调用方自己 `json.dumps`：向量缓存每条规则上千个
        浮点，`indent=2` 会把文件放大数倍；而"紧凑"与"原子"必须是同一件事，
        否则调用方会为了体积退回裸 `write_text`。
        """
        target = tmp_path / "embeddings.json"

        atomic_write_json(target, {"J1": {"embedding": [0.1, 0.2, 0.3]}}, indent=None)

        raw = target.read_text(encoding="utf-8")
        assert "\n" not in raw
        assert json.loads(raw) == {"J1": {"embedding": [0.1, 0.2, 0.3]}}


class TestAtomicWriteJsonBackup:
    def test_backup_captures_original_before_overwrite(self, tmp_path: Path) -> None:
        """backup_dir 非空且目标已存在：覆盖前备份原始内容。"""
        target = tmp_path / "progress_7.json"
        target.write_text(json.dumps({"urId": 7, "stage": "original"}), encoding="utf-8")
        backup_dir = tmp_path / "backup"

        atomic_write_json(target, {"urId": 7, "stage": "updated"}, backup_dir=backup_dir)

        backup_file = backup_dir / "progress_7.json"
        assert backup_file.exists()
        # 备份保留覆盖前的原始内容
        assert json.loads(backup_file.read_text(encoding="utf-8")) == {
            "urId": 7,
            "stage": "original",
        }
        # 目标已是新内容
        assert json.loads(target.read_text(encoding="utf-8")) == {"urId": 7, "stage": "updated"}

    def test_no_backup_when_target_absent(self, tmp_path: Path) -> None:
        """backup_dir 非空但目标不存在：只写不备份（无可备份内容）。"""
        target = tmp_path / "progress_8.json"
        backup_dir = tmp_path / "backup"

        atomic_write_json(target, {"urId": 8}, backup_dir=backup_dir)

        assert target.exists()
        assert not (backup_dir / "progress_8.json").exists()

    def test_no_backup_when_backup_dir_none(self, tmp_path: Path) -> None:
        """backup_dir=None（默认）：即使目标已存在也不产生备份。"""
        target = tmp_path / "progress_9.json"
        target.write_text(json.dumps({"urId": 9, "stage": "original"}), encoding="utf-8")

        atomic_write_json(target, {"urId": 9, "stage": "updated"})

        assert list(tmp_path.glob("**/progress_9.json")) == [target]
        assert json.loads(target.read_text(encoding="utf-8")) == {"urId": 9, "stage": "updated"}

    def test_backup_dir_created_when_missing(self, tmp_path: Path) -> None:
        """备份目录不存在时自动创建。"""
        target = tmp_path / "progress_10.json"
        target.write_text(json.dumps({"urId": 10}), encoding="utf-8")
        backup_dir = tmp_path / "nested" / "backup"

        atomic_write_json(target, {"urId": 10, "v": 2}, backup_dir=backup_dir)

        assert backup_dir.exists()
        assert (backup_dir / "progress_10.json").exists()
