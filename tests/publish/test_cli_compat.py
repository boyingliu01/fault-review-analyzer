"""D1 兼容面（REQ-8 / AC-18）：argv 归一化矩阵与命令注册一致性。

`fault-review <单号>` 是既有分发契约；改成命令组后必须由 main() 把 `review` 注入
**首位**，而不是依赖用户改写调用。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
import typer
from typer.testing import CliRunner

from src.cli.review_entry import KNOWN_COMMANDS, _normalize_argv, app, main

if TYPE_CHECKING:
    import click


# @test REQ-8
class TestArgvMatrix:
    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            ([], ["review"]),
            (["review", "123"], ["review", "123"]),
            (["publish", "123"], ["publish", "123"]),
            (["--help"], ["--help"]),
            (["123"], ["review", "123"]),
            (["123", "--no-llm"], ["review", "123", "--no-llm"]),
            (["--apply", "123"], ["review", "--apply", "123"]),
            (["--user-id", "7", "123"], ["review", "--user-id", "7", "123"]),
            (["-c", "cfg.yaml", "123"], ["review", "-c", "cfg.yaml", "123"]),
        ],
    )
    def test_matrix(self, argv: list[str], expected: list[str]) -> None:
        assert _normalize_argv(argv) == expected

    def test_known_commands_match_registered(self) -> None:
        # get_command 的 stub 返回 click.Command，多命令 app 运行时是 Group。
        command = cast("click.Group", typer.main.get_command(app))
        assert set(command.commands) == set(KNOWN_COMMANDS)


class TestUnchangedEntry:
    def test_console_script_targets_main(self) -> None:
        """D1：console script 必须落到 main，否则 `fault-review <单号>` 丢了归一化。

        `app` 已是双命令组，直连 app 的入口会把单号当未知命令（退出 2）——
        这条兼容面只能靠打包声明 + main() 实现两处同时成立。
        """
        tomllib = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")
        root = Path(__file__).resolve().parents[2]
        config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        assert config["project"]["scripts"]["fault-review"] == "src.cli.review_entry:main"

    def test_group_help_lists_both_commands(self) -> None:
        result = CliRunner().invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "publish" in result.output
        assert "review" in result.output

    def test_no_args_keeps_missing_task_id_exit_two(self) -> None:
        with pytest.raises(SystemExit) as exc:
            main([])
        assert exc.value.code == 2

    def test_typo_hint_goes_to_stderr_and_keeps_exit_two(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["fault-review", "publsh", "123"])
        with pytest.raises(SystemExit) as exc:
            main()
        captured = capsys.readouterr()
        assert exc.value.code == 2
        assert "是否想用 publish？" in captured.err

    def test_numeric_ticket_goes_through_review_validation(self) -> None:
        """`fault-review abc` 归一化后应落在 review 的 TASK_ID 解析上（退出 2）。"""
        result = CliRunner().invoke(app, _normalize_argv(["abc"]))
        assert result.exit_code == 2
        assert "Invalid value" in result.output or "TASK_ID" in result.output

    def test_option_first_is_not_swallowed_by_review(self) -> None:
        """`--apply 123` 必须变成 `review --apply 123`（未知选项），而不是 `--apply review 123`。"""
        assert _normalize_argv(["--apply", "123"]) == ["review", "--apply", "123"]
        result = CliRunner().invoke(app, _normalize_argv(["--apply", "123"]))
        assert result.exit_code == 2
