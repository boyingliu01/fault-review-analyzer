"""`fault-review`（issue #26：单故障复盘 skill 入口）的功能测试。

口径：全程离线——故障单预置进临时 SQLite 缓存、分析走 `--no-llm`、配置用 tmp 里
现写的一份 yaml。所以这里断言的是**入口有没有把链路接对、产物有没有落对**，
不是分析质量（分析质量的锁在 tests/analyzer、tests/report 各自那里）。

为什么值得单独测：#26 的交付形态是"新团队 pip 装完就能跑"，他们不会去读
`tests/analyzer/*`，只会跑这一条命令。入口的默认值、格式映射、退出码就是他们的契约。
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from typer.testing import CliRunner

from src.analyzer.model_seats import ModelSeat, SeatAudit, SeatVerdict
from src.analyzer.pipeline import PipelineResult
from src.cache.manager import CacheManager
from src.cli.review_entry import DEFAULT_PROFILE_PATH, app
from src.config import ConfigManager
from src.report.generator import REVIEW_DISCLAIMER
from tests.knowledge.conftest import HAS_REAL_STANDARDS

if TYPE_CHECKING:
    from typer.testing import Result

TASK_ID = 900001  # sample_data 的合成号段，避免与真实单号撞


def _output(result: Result) -> str:
    """取命令的全部回显。

    click 8.2 起 `CliRunner` 不再合并 stdout/stderr（`mix_stderr` 参数被移除），
    而老版本里 `result.stderr` 在合并模式下会抛 ValueError。这里两种都兜住，
    免得为了一个版本差异把断言写成只查 stdout（那恰好看不见我们走 stderr 的报错）。
    """
    chunks = [result.output]
    for attr in ("stdout", "stderr"):
        try:
            value = getattr(result, attr)
        except (AttributeError, ValueError):
            continue
        if value and value not in chunks:
            chunks.append(value)
    return "\n".join(chunks)


def _task_dict() -> dict[str, Any]:
    """最小可通过 TaskInfo 解析的故障单（形状对齐 e2e 的 CLI 夹具）。"""
    return {
        "task_id": TASK_ID,
        "title": "配置变更未同步导致缓存击穿",
        "description": "发布后配置中心未下发新超时参数，缓存批量过期，DB 连接池被打满。",
        "status": "resolved",
        "priority": "high",
        "create_time": "2026-08-23T10:00:00",
        "resolve_time": "2026-08-23T14:00:00",
        "development": {
            "commits": [
                {
                    "commit_id": "a1b2c3d4",
                    "message": "调整缓存超时默认值",
                    "time": "2026-08-23T09:00:00",
                    "changes": ["src/cache/config.py"],
                }
            ],
            "code_changes": [],
            "code_reviews": [],
        },
        "production": {
            "incident_time": "2026-08-23T11:00:00",
            "symptoms": "接口批量超时，DB 连接数打满",
            "logs": ["ERROR: connection pool exhausted"],
            "stack_traces": [],
            "resolution": "回滚配置并重启服务",
            "timeline": [],
        },
    }


def _render_nothing(*_args: Any, **_kwargs: Any) -> str:
    """替身：让"渲染"返回空串，模拟产物内容缺失。

    写成函数而不是 lambda 只为过 ruff 的 ARG005；语义上两者没区别。
    """
    return ""


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def workspace(tmp_path: Path) -> dict[str, Path]:
    """预置缓存 + 一份满足校验的最小配置（LLM key 故意留空）。

    llm.api_key 留空是本夹具的**用途**之一：入口的 `_preflight_or_exit` 必须在
    "要 LLM 却没 key" 时拒绝启动，所以这里给出的就是一台"凭据还没配全"的机器。
    """
    cache_db = tmp_path / "cache.db"
    with CacheManager(db_path=cache_db, ttl=3600) as manager:
        manager.save_task(TASK_ID, _task_dict())

    config_path = tmp_path / "config.yaml"
    # 正斜杠：Windows 反斜杠在 YAML 双引号里是转义符
    config_path.write_text(
        f"""\
api:
  base_url: "https://example.invalid"
  timeout: 30
  retry: 1
  api_key: "test-token"
llm:
  provider: "openai"
  model: "gpt-4"
  api_key: ""
embedding:
  provider: "openai"
  model: "text-embedding-3-small"
  api_key: ""
cache:
  db_path: "{cache_db.as_posix()}"
  ttl: 3600
  enabled: true
output:
  directory: "{(tmp_path / "output").as_posix()}"
""",
        encoding="utf-8",
    )
    return {
        "config": config_path,
        "cache_db": cache_db,
        "out": tmp_path / "review-out",
    }


def _base_args(ws: dict[str, Path]) -> list[str]:
    # v0.9 起 fault-review 是命令组：`fault-review <单号>` 由 main() 归一化成
    # `review <单号>`，CliRunner 直接调 app 时必须显式给子命令。
    return [
        "review",
        str(TASK_ID),
        "-c",
        str(ws["config"]),
        "-o",
        str(ws["out"]),
    ]


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="需要真实规范库（公司资产，不随公开仓分发）；本组断言依赖真实规则的匹配结果",
)
class TestReviewSingleHappyPath:
    """一条命令 → 两份文件，且两份出自同一次渲染。"""

    def test_default_formats_write_json_and_html(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)

        json_path = workspace["out"] / f"review_{TASK_ID}.json"
        html_path = workspace["out"] / f"review_{TASK_ID}.html"
        assert json_path.is_file(), (
            f"缺 JSON 产物：{sorted(p.name for p in json_path.parent.iterdir())}"
        )
        assert html_path.is_file(), "缺 HTML 产物"

        payload = json.loads(json_path.read_text(encoding="utf-8"))
        # #26 预研事实 4 的教训：JSON 分支曾只 dump 5 个键，给 LLM 读的那份比给人读的
        # 还少一半信息。这四个键是"复盘全链路"的骨架，缺一个就是映射又被抄漏了。
        for key in (
            "root_causes",
            "violations",
            "standard_matches",
            "code_change_analysis",
            "conclusion_review",
            "delphi_review",
            "improvements",
        ):
            assert key in payload, f"JSON 产物缺 {key} 顶层键"

    def test_disclaimer_lands_in_both_artifacts(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        """边界声明必须进产物本身。

        实际用法是把 HTML/JSON 直接转发给研发团队，手册不会跟着走；只在手册里写
        "这是参考输入"等于没写。
        """
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)

        json_text = (workspace["out"] / f"review_{TASK_ID}.json").read_text(encoding="utf-8")
        html_text = (workspace["out"] / f"review_{TASK_ID}.html").read_text(encoding="utf-8")
        assert REVIEW_DISCLAIMER in json_text, "JSON 的 metadata.disclaimer 丢了"
        assert REVIEW_DISCLAIMER in html_text, "HTML 页脚的边界声明丢了"

    def test_markdown_format_is_honored(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        result = runner.invoke(
            app, _base_args(workspace) + ["--no-llm", "-f", "markdown", "-f", "json"]
        )
        assert result.exit_code == 0, _output(result)
        assert (workspace["out"] / f"review_{TASK_ID}.md").is_file()
        assert (workspace["out"] / f"review_{TASK_ID}.json").is_file()
        assert not (workspace["out"] / f"review_{TASK_ID}.html").exists(), (
            "显式点了格式，就不该再顺带产出默认里的 HTML"
        )

    def test_fresh_flag_ignores_cache_and_fails_loudly(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        """`--fresh` 真的绕过缓存：缓存里有单也拿不到 → 退出码 1。

        反向证明 `--fresh` 不是个装饰参数（它同时是"缓存里那份是不是旧的"唯一旋钮）。
        域名是 .invalid，解析失败也不会打出真实客户数据。
        """
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm", "--fresh"])
        assert result.exit_code == 1, _output(result)
        assert "[失败]" in _output(result)


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="需要真实规范库（公司资产，不随公开仓分发）；本组断言依赖真实规则的匹配结果",
)
class TestReviewSingleArgumentGuardrails:
    """参数与凭据的守门：宁可启动就拒，不要跑完十几分钟给一份哑产物。"""

    @pytest.mark.parametrize("bad", ["pdf", "excel", "xlsx"])
    def test_unimplemented_formats_rejected(
        self, runner: CliRunner, workspace: dict[str, Path], bad: str
    ) -> None:
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm", "-f", bad])
        assert result.exit_code != 0
        assert "未实现" in _output(result)

    def test_unknown_format_rejected(self, runner: CliRunner, workspace: dict[str, Path]) -> None:
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm", "-f", "docx"])
        assert result.exit_code != 0
        assert "未知格式" in _output(result)

    def test_llm_default_without_key_exits_2(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        """入口默认 `--llm`，没配 key 必须 exit 2 而不是跑完给一份只有规则初筛的产物。"""
        result = runner.invoke(app, _base_args(workspace))
        assert result.exit_code == 2, _output(result)
        output = _output(result)
        assert "LLM_API_KEY 未配置" in output
        assert "--no-llm" in output, "报错得给出下一步怎么走"

    def test_explicit_delphi_review_without_key_exits_2(
        self, runner: CliRunner, workspace: dict[str, Path]
    ) -> None:
        """`--no-llm --delphi-review` 是自相矛盾的组合，必须失败。

        复审器在无 key 时返回 None、整步静默跳过，产物里的 review 字段是 null；
        "复核通过"和"一次都没复核"在 JSON 里长得一模一样，只能靠退出码分开。
        #76 起因在有 key 的机器上这条放行过，互斥判定已提到 key 检查之前。
        """
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm", "--delphi-review"])
        assert result.exit_code == 2, _output(result)
        assert "互斥" in _output(result)

    def test_no_llm_with_explicit_delphi_review_exits_2_even_with_key(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """#76：有 key 时两者仍互斥。

        修复前这条组合会放行并**真的跑复审**（执行侧不看 use_llm），既违背
        `--no-llm` 的公开契约，也让 degradations 与产物自相矛盾。现在执行侧已按
        `use_llm` 关掉复审，静默忽略显式 `--delphi-review` 同样不行——只能拒绝。
        """
        monkeypatch.setenv("LLM_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid")
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm", "--delphi-review"])
        assert result.exit_code == 2, _output(result)
        assert "互斥" in _output(result), "报错要说明为什么不能同时给"

    def test_no_llm_never_constructs_reviewers(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """#76 端到端锁：配置档两处复审全开 + 有 key，`--no-llm` 仍不许建复审器。

        这是缺陷原始形态的复现条件（skill 档默认 `review.enabled: true` 与
        `conclusion_review.enabled: true`，`.env` 有 key）。构造即抛错，因此
        "跑了复审却没报错"和"根本没跑"在结果上不可能混淆。
        """
        monkeypatch.setenv("LLM_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid")
        workspace["config"].write_text(
            workspace["config"].read_text(encoding="utf-8")
            + "\nreview:\n  enabled: true\n  conclusion_review:\n    enabled: true\n",
            encoding="utf-8",
        )

        def _boom(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("--no-llm 下不许构造复审器（#76）")

        monkeypatch.setattr("src.analyzer.pipeline.DelphiViolationReviewer", _boom)
        monkeypatch.setattr("src.analyzer.pipeline.ConclusionReviewer", _boom)

        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)

        payload = json.loads(
            (workspace["out"] / f"review_{TASK_ID}.json").read_text(encoding="utf-8")
        )
        assert payload["delphi_review"] is None
        assert payload["conclusion_review"] is None

    def test_missing_render_is_not_silently_skipped(
        self, runner: CliRunner, workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """某格式渲染成空串 → exit 3，而不是"少一个文件"就收工。"""
        monkeypatch.setattr(
            "src.analyzer.pipeline.AnalysisPipeline._generate_report", _render_nothing
        )
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 3, _output(result)
        assert "没有产出内容" in _output(result)

    def test_pipeline_error_exits_1(
        self, runner: CliRunner, workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """分析失败（pipeline 永不抛异常，用 result.error 表达）→ 退出码 1。"""

        class _FailingPipeline:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def run_single(self, task_id: int, **kwargs: Any) -> PipelineResult:
                return PipelineResult(task_id=task_id, error="Task not found")

            async def close(self) -> None:
                pass

        monkeypatch.setattr("src.cli.review_entry.AnalysisPipeline", _FailingPipeline)
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 1, _output(result)
        assert "Task not found" in _output(result)
        # 失败消息被掩蔽过（#9：不让异常细节外泄），所以必须给一条能自查的线索，
        # 否则每个团队都得先学会读 loguru 的 extra 字段。
        output = _output(result)
        match = re.search(r"日志关联 id：([0-9a-f]{12})", output)
        assert match, f"失败时没给出日志关联 id：{output!r}"
        assert not (workspace["out"] / f"review_{TASK_ID}.json").exists(), (
            "失败时不该留下半成品产物"
        )


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="本组断言「源码检出自带规范库」，而公开仓按设计不含公司规范库",
)
class TestStandardsLibraryPreflight:
    """规范库为空 → 启动就拒（k8 干净 venv 装 wheel 实测抓到的交付缺陷）。

    `packages = ["src"]` 意味着 wheel 里没有 `data/standards/`，装完必然 0 条规则；
    修之前只有一行 WARNING，然后照常产出一份 `standard_matches` 空白的产物——
    那看起来像"这单没违规"，实际是"没有规范可比"。
    """

    def test_empty_standards_library_exits_2(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("STANDARDS_DATA_DIR", str(tmp_path / "no-standards-here"))
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 2, _output(result)
        output = _output(result)
        assert "没有规范可比" in output, "报错得说清空库产物意味着什么"
        assert "STANDARDS_DATA_DIR" in output, "报错得给出唯一的出口"
        assert not (workspace["out"] / f"review_{TASK_ID}.json").exists(), (
            "规范库为空时不该留下看起来完整的产物"
        )

    def test_standards_data_dir_override_is_honored(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """指向有规则的目录就能跑通——证明 exit 2 判的是规则数，不是"路径不可信"。"""
        lib = tmp_path / "exported-standards"
        lib.mkdir()
        (lib / "demo_standards.json").write_text(
            json.dumps(
                {
                    "category": "demo",
                    "name": "测试用规范",
                    "rules": [
                        {"id": "demo-001", "title": "示例条款", "content": "内容", "level": "强制"}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("STANDARDS_DATA_DIR", str(lib))
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)
        assert (workspace["out"] / f"review_{TASK_ID}.json").is_file()

    def test_repo_checkout_passes_preflight_without_override(
        self, runner: CliRunner, workspace: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """源码检出（含 `data/standards/production`）不需要任何环境变量即可通过预检。

        锁的是手册 §4 那条离线自检路径的前提；哪天 production 目录不再随仓分发，
        这里先红，而不是让用户照手册做自检时被一句"规范库为空"挡住。
        """
        monkeypatch.delenv("STANDARDS_DATA_DIR", raising=False)
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="本组经 review 入口跑完整链路，需要真实规范库（公司资产，不随公开仓分发）",
)
class TestSkillProfileIsEffective:
    """随包配置档：开关必须真的落到 AppConfig 上，否则"看着能配、实际没人读"。"""

    def test_profile_ships_with_delphi_fully_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """skill 档开启两处 Delphi 复审，且 reviewer 模型退回继承主模型。

        `model: ""` 是刻意的：默认工厂写的是公司网关的两个具体模型名，别的团队
        的网关上不存在 → 专家调用全失败 → 复审兜底成 diverged，产物看起来"复核过、
        结论分歧待人工"，实际一次都没复核。
        """
        assert DEFAULT_PROFILE_PATH.is_file(), "skill 配置档没随包生成"
        monkeypatch.setattr(ConfigManager, "LOAD_DEFAULT_CONFIG", False)
        manager = ConfigManager(DEFAULT_PROFILE_PATH)
        manager.load(validate=False)
        review = manager.get_config().review

        assert review.enabled is True
        assert review.conclusion_review.enabled is True
        assert review.conclusion_review.reviewers, "reviewers 被解析空了，复审将无人可用"
        assert [r.model for r in review.conclusion_review.reviewers] == ["", ""], (
            "分发档里的 reviewer 模型必须留空（继承 llm.model），"
            "写死公司网关模型名等于给别的团队埋一条静默失败"
        )

    def test_delphi_toggle_overrides_loaded_config(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`--no-delphi-review` 要真的把两个开关关掉（改的是 get_config() 那份缓存）。"""
        from src.cli import review_entry

        args = _base_args(workspace) + ["--no-llm", "--no-delphi-review"]
        seen: dict[str, bool] = {}

        class _SpyPipeline:
            def __init__(self, manager: ConfigManager, *args: Any, **kwargs: Any) -> None:
                review = manager.get_config().review
                seen["violations"] = review.enabled
                seen["conclusions"] = review.conclusion_review.enabled

            async def run_single(self, task_id: int) -> PipelineResult:
                return PipelineResult(task_id=task_id, error="stop here")

            async def close(self) -> None:
                pass

        # 用 monkeypatch 而不是直接给模块属性赋值：替身类和 AnalysisPipeline 不是
        # 同一个类型，直接赋值会被 mypy 判成 "Cannot assign to a type"（tests 面
        # 的 mypy 是门禁实跑的），用 ignore 压掉等于把契约写歪。
        monkeypatch.setattr(review_entry, "AnalysisPipeline", _SpyPipeline)

        result = runner.invoke(app, args)

        assert result.exit_code == 1, _output(result)
        assert seen == {"violations": False, "conclusions": False}, (
            f"--no-delphi-review 没有落到配置上：{seen}"
        )


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="需要真实规范库（公司资产，不随公开仓分发）；本组断言依赖真实规则的匹配结果",
)
class TestSeatPreflight:
    """#87：运行入口的席位归属闸门（自检之外的第二道）。

    `fault-review-check` 是"装完先跑一次"的自检；日常执行的这条命令才是数据真正
    出网的地方，所以同一条判据必须落在入口上。这里只锁**闸门行为**（阻断/放行/
    放行后留痕），判据本身的正确性在 tests/analyzer/test_model_seats.py。
    """

    def _external_audit(self, cfg: Any) -> SeatAudit:
        seat = ModelSeat("主分析", "s-qwen3.8-flash", "https://llm.example.invalid", "sk-test")
        return SeatAudit(verdicts=[SeatVerdict(seat, "通义千问", False)])

    def _spy_pipeline(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
        from src.cli import review_entry

        built: dict[str, int] = {"count": 0}

        class _StopPipeline:
            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                built["count"] += 1

            async def run_single(self, task_id: int, **_kwargs: Any) -> PipelineResult:
                return PipelineResult(task_id=task_id, error="stop here")

            async def close(self) -> None:
                pass

        monkeypatch.setattr(review_entry, "AnalysisPipeline", _StopPipeline)
        return built

    def test_external_seat_blocks_run_by_default(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from src.cli import review_entry

        monkeypatch.setenv("LLM_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid")
        monkeypatch.setattr(review_entry, "audit_seats", self._external_audit)
        built = self._spy_pipeline(monkeypatch)

        result = runner.invoke(app, _base_args(workspace))

        assert result.exit_code == 2, _output(result)
        assert built["count"] == 0, "席位不合规必须在分析开始前阻断"
        out = _output(result)
        assert "外部渠道" in out
        assert "REQUIRE_INTERNAL_MODEL=false" in out, "报错要给出显式放行的出口"

    def test_waived_external_seat_runs_and_leaves_a_degradation(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """显式放行不是"跳过检查"：产物里必须能看出数据出过本地席位。"""
        from src.cli import review_entry

        monkeypatch.setenv("LLM_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid")
        monkeypatch.setenv("REQUIRE_INTERNAL_MODEL", "false")
        monkeypatch.setattr(review_entry, "audit_seats", self._external_audit)
        built = self._spy_pipeline(monkeypatch)

        result = runner.invoke(app, _base_args(workspace))

        assert built["count"] == 1, _output(result)
        assert result.exit_code == 1, "替身 pipeline 以 error 收尾（验证已进入执行链路）"
        out = _output(result)
        assert "本次使用了外部渠道模型" in out
        assert "s-qwen3.8-flash" in out

    def test_unverifiable_catalog_is_not_a_pass(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from src.cli import review_entry

        def _unknown(_cfg: Any) -> SeatAudit:
            seat = ModelSeat(
                "主分析", "local-qwen3.8-27b", "https://llm.example.invalid", "sk-test"
            )
            return SeatAudit(
                verdicts=[SeatVerdict(seat, "", None, "模型目录不可达，无法核对归属")],
                catalog_errors=["https://llm.example.invalid：模型目录不可达（请求失败）"],
            )

        monkeypatch.setenv("LLM_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid")
        monkeypatch.setattr(review_entry, "audit_seats", _unknown)
        built = self._spy_pipeline(monkeypatch)

        result = runner.invoke(app, _base_args(workspace))

        assert result.exit_code == 2, "拿不到证据 ≠ 合规"
        assert built["count"] == 0
        assert "模型目录不可达" in _output(result)

    def test_no_llm_skips_seat_audit(
        self,
        runner: CliRunner,
        workspace: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`--no-llm` 不发任何模型请求，席位归属无从谈起，也不该去查目录。"""
        from src.cli import review_entry

        def _boom(_cfg: Any) -> SeatAudit:
            raise AssertionError("--no-llm 下不许查模型目录")

        monkeypatch.setattr(review_entry, "audit_seats", _boom)
        result = runner.invoke(app, _base_args(workspace) + ["--no-llm"])
        assert result.exit_code == 0, _output(result)


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason="需要真实规范库（公司资产，不随公开仓分发）；本组断言依赖真实规则的匹配结果",
)
class TestOfflineSmokeFixture:
    """仓内合成样本必须能被**真实链路**读起来——这是无凭据时唯一的自检路径。

    历史形态（本次修掉）：`sample_data/cache.db` 的 commits 只有 `diff`，
    `align_duplicate_conclusions.py` 裸 SELECT 能用，但任何经 `TaskInfo(**cached)`
    的读取都会死在 pydantic 必填校验上，而 skill 入口恰好走这条口。结果就是
    "新团队装完、还没拿到 token 时想先验证一下装对没有"这条路一直是断的，
    而且报错长得像代码坏了，不像样本坏了。

    用只读 URI 打开：这些用例跑完不许让被跟踪的 fixture 变脏。
    """

    REPO_ROOT = Path(__file__).resolve().parents[1]
    SAMPLE_DIR = REPO_ROOT / "sample_data"

    def _rows(self) -> list[dict[str, Any]]:
        import sqlite3

        # immutable=1：样本库是静态夹具，跳过锁面。否则 WAL 模式（历史遗留属性，
        # 已在 gen_sample_fixtures.py 收尾转 DELETE 模式）下只读打开也会再生
        # -shm/-wal 边车，弄脏 sample_data。
        uri = f"file:{(self.SAMPLE_DIR / 'cache.db').as_posix()}?mode=ro&immutable=1"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT task_id, data FROM cache ORDER BY task_id").fetchall()
        return [json.loads(row["data"]) for row in rows]

    def test_every_sample_row_parses_as_taskinfo(self) -> None:
        from src.api.models import TaskInfo

        rows = self._rows()
        assert rows, "sample_data/cache.db 里没有样本，夹具生成脚本可能没跑"
        for row in rows:
            task = TaskInfo(**row)  # 形状不符会在这里抛 ValidationError
            assert task.development is not None, f"样本 {task.task_id} 缺 development"
            assert task.development.commits, f"样本 {task.task_id} 没有代码提交，diff 链路测不到"

    def test_offline_smoke_command_produces_both_artifacts(
        self, runner: CliRunner, tmp_path: Path
    ) -> None:
        """手册里那条"没有 token 也能先验证安装"的命令，必须真能跑通。

        断言的是命令形态本身（占位 token + 指向 sample 库的配置 + `--no-llm`），
        所以文档写错、配置样例失效或链路回退都会在这里露出来。
        """
        urids: list[int] = json.loads(
            (self.SAMPLE_DIR / "all_urids.json").read_text(encoding="utf-8")
        )["urids"]
        assert urids, "all_urids.json 为空，冒烟无从下手"
        task_id = urids[0]

        # ⚠️ 冒烟跑的是**真实链路**（含 CacheManager 的 WAL 打开 + checkpoint），
        # 直指被跟踪的 sample_data/cache.db 会把 fixture 跑脏（git status 恒 M）。
        # 先拷贝到 tmp_path，语义不变（同一份样本数据、同一条链路），夹具只读。
        sample_db_copy = tmp_path / "cache.db"
        shutil.copy2(self.SAMPLE_DIR / "cache.db", sample_db_copy)

        config_path = tmp_path / "offline-smoke.yaml"
        config_path.write_text(
            "api:\n"
            '  base_url: "https://example.invalid"\n'
            "  timeout: 5\n"
            "  retry: 1\n"
            '  api_key: "placeholder-offline-smoke"\n'
            "cache:\n"
            f'  db_path: "{sample_db_copy.as_posix()}"\n'
            "  ttl: 3600\n"
            "  enabled: true\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "smoke-out"

        result = runner.invoke(
            app,
            ["review", str(task_id), "--no-llm", "-c", str(config_path), "-o", str(out_dir)],
        )
        assert result.exit_code == 0, _output(result)
        assert (out_dir / f"review_{task_id}.json").is_file()
        assert (out_dir / f"review_{task_id}.html").is_file()
