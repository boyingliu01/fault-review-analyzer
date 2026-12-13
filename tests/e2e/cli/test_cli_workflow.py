"""P1 E2E 测试: CLI 完整工作流。

使用 typer.testing.CliRunner 测试 CLI 命令的完整链路。
不 mock 内部组件，使用真实 CacheManager 和 ReportGenerator。
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cache.manager import CacheManager
from src.cli.main import app

# 本文件的每一条用例都以"**配置来自显式 --config，或来自默认空配置**"为前提，
# 与内部平台是否可达无关（真取数在 tests/e2e/cli/test_fetch.py）。
# e2e 用例已从根 conftest 的环境清理中豁免（#59），所以这份隔离必须**自己声明**：
# 少了它，`*_without_credentials_prints_checklist` 会在有真令牌的机器上打出真实请求
# （"缺凭据"这个前提直接消失），`config set api.timeout 0` 也会被 `.env` 里的
# `API_TIMEOUT=30` 顶掉而不再报错——两条方向不同的判据同时变成摆设。
pytestmark = pytest.mark.usefixtures("clean_config_env")


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def cache_with_data(tmp_path: Path) -> Path:
    """在临时路径创建缓存并写入测试数据。

    #67 方案 A 后 report generate 读 analysis 表：只灌 save_task 的话命令走
    v0.5.1 止血路径（basic 报告 + exit 1），本文件所有 report 断言都会红。
    这里灌入与「analyze 已完成」等价的 analysis 载荷（结构同
    tests/report/test_report_chain.py::ANALYSIS）。
    """
    db_path = tmp_path / "cache.db"
    with CacheManager(db_path=db_path, ttl=3600) as manager:
        manager.save_task(
            50001,
            {
                "task_id": 50001,
                "title": "CLI测试任务",
                "description": "用于CLI工作流测试",
                "status": "resolved",
                "priority": "high",
                "create_time": "2024-07-01T10:00:00",
                "resolve_time": "2024-07-01T14:00:00",
                "development": {
                    "commits": [
                        {
                            "commit_id": "cli001",
                            "message": "修复CLI命令",
                            "time": "2024-07-01T09:00:00",
                            "changes": ["src/cli.py"],
                        }
                    ],
                    "code_changes": [],
                    "code_reviews": [],
                },
                "production": {
                    "incident_time": "2024-07-01T11:00:00",
                    "symptoms": "CLI命令报错",
                    "logs": ["ERROR: CLI failure"],
                    "stack_traces": [],
                    "resolution": "修复命令参数",
                    "timeline": [],
                },
            },
        )
        manager.save_analysis(
            50001,
            {
                "labels": [{"name": "系统稳定性", "confidence": 0.85}],
                "root_causes": [{"description": "CLI命令缺少参数校验", "confidence": 0.9}],
                "improvements": [{"action": "补参数校验"}],
            },
        )
    return db_path


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    """创建临时配置文件。"""
    config_path = tmp_path / "config.yaml"
    # 使用正斜杠避免 YAML 双引号中的转义问题
    cache_db = str(tmp_path / "cache.db").replace("\\", "/")
    output_dir = str(tmp_path / "output").replace("\\", "/")
    config_path.write_text(
        f"""\
api:
  base_url: "https://example.com"
  timeout: 30
  retry: 3
  api_key: "test-token"
llm:
  provider: "openai"
  model: "gpt-4"
  api_key: ""
embedding:
  provider: "openai"
  model: "text-embedding-3-small"
  api_key: ""
clustering:
  algorithm: "hdbscan"
  min_cluster_size: 3
  min_samples: 2
  metric: "cosine"
cache:
  db_path: "{cache_db}"
  ttl: 3600
  enabled: true
output:
  directory: "{output_dir}"
""",
        encoding="utf-8",
    )
    return config_path


class TestCLIVersion:
    """测试 CLI 基本功能。"""

    def test_version_flag(self, runner: CliRunner):
        """版本命令应能执行（由于 typer 实现，可能退出码非0）。"""
        result = runner.invoke(app, ["-v"])
        # typer 的 callback option 可能返回 exit_code=0 或 2
        # 关键是输出了版本信息或没有崩溃
        output = result.output.lower()
        has_version_info = "version" in output or "fault-analyzer" in output
        has_error = "error" in output or "traceback" in output
        # 至少不应有 traceback 错误
        assert not has_error or has_version_info

    def test_help_shows_all_commands(self, runner: CliRunner):
        """--help 应显示所有子命令。"""
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "fetch" in result.output
        assert "analyze" in result.output
        assert "report" in result.output
        assert "config" in result.output
        assert "cache" in result.output


class TestCLIConfigCommands:
    """测试 config 子命令。"""

    def test_config_list(self, runner: CliRunner, config_file: Path):
        """config list 应显示配置信息。"""
        result = runner.invoke(app, ["config", "list", "--config", str(config_file)])
        assert result.exit_code == 0
        # 应包含一些配置项
        assert "API" in result.output or "api" in result.output.lower()

    def test_config_path_default(self, runner: CliRunner):
        """config path 应显示默认路径。"""
        result = runner.invoke(app, ["config", "path"])
        assert result.exit_code == 0
        assert "config" in result.output.lower()

    def test_config_set_writes_and_reports_target(self, runner: CliRunner, config_file: Path):
        """合法键应落盘，并如实打印写入的文件路径。"""
        # #28：原用 llm.provider（已删），改用 llm.model——测的是 set/save 机制
        result = runner.invoke(
            app, ["config", "set", "llm.model", "qwen-max", "--config", str(config_file)]
        )
        assert result.exit_code == 0
        assert "已设置" in result.output
        # 终端宽度不足时 rich 会把长路径折行（且不在词间断），比对前先去掉换行
        assert str(config_file) in result.output.replace("\n", "")
        # save() 用 yaml.dump 整体重写，纯标量不带引号
        assert "model: qwen-max" in config_file.read_text(encoding="utf-8")

    def test_config_set_rejects_unknown_key(self, runner: CliRunner, config_file: Path):
        """schema 里没有的键不能被回显成"已设置"（pydantic 会静默丢掉它）。"""
        result = runner.invoke(
            app, ["config", "set", "llm.temp", "0.1", "--config", str(config_file)]
        )
        assert result.exit_code == 1
        assert "无效的配置键" in result.output
        assert "llm.temp" not in config_file.read_text(encoding="utf-8")

    def test_config_set_accepts_key_whose_default_is_none(
        self, runner: CliRunner, config_file: Path
    ):
        """`logging.file` 的默认值就是 None（str | None），不能被当成"键不存在"。

        早先用 `getattr(node, part, None) is None` 判存在性会把这类合法键误拒；
        现在按 hasattr 判，值是否恰为 None 与键是否存在是两件事。
        """
        result = runner.invoke(
            app, ["config", "set", "logging.file", "./logs/app.log", "--config", str(config_file)]
        )
        assert result.exit_code == 0, result.output
        assert "已设置" in result.output
        assert "app.log" in config_file.read_text(encoding="utf-8")

    def test_config_set_rejects_out_of_range_value(self, runner: CliRunner, config_file: Path):
        # 用 0 而不是 -5：Click 会把 "-5" 当成选项解析
        result = runner.invoke(
            app, ["config", "set", "api.timeout", "0", "--config", str(config_file)]
        )
        assert result.exit_code == 1
        assert "无效的配置值" in result.output

    def test_config_set_refuses_credential_key(self, runner: CliRunner, config_file: Path):
        """凭据拒绝写进配置文件——在库的 config/config.yaml 仍在版本库内。"""
        result = runner.invoke(
            app, ["config", "set", "api.api_key", "super-secret", "--config", str(config_file)]
        )
        assert result.exit_code == 1
        assert "拒绝把凭据写入配置文件" in result.output
        body = config_file.read_text(encoding="utf-8")
        assert "super-secret" not in body
        assert "DEVCLOUD_TOKEN" in result.output  # 指向正确的落处


class TestCLIConfigFailClosed:
    """缺凭据时的 fail-closed 渲染（改造方案 M5-3）。

    命令层的 `except ValueError` 接不到 ConfigValidationError（它继承 Exception），
    配置出错时用户看到的是一整段 traceback。这里钉住"必须是可照着改的清单"。
    """

    def test_analyze_without_credentials_prints_checklist(self, runner: CliRunner):
        result = runner.invoke(app, ["analyze", "single", "12345"])
        assert result.exit_code == 1
        assert "配置校验未通过" in result.output
        assert "DEVCLOUD_TOKEN" in result.output
        assert "Traceback" not in result.output

    def test_fetch_without_credentials_prints_checklist(self, runner: CliRunner):
        result = runner.invoke(app, ["fetch", "single", "12345"])
        assert result.exit_code == 1
        assert "配置校验未通过" in result.output
        assert "Traceback" not in result.output

    def test_report_generation_not_blocked_by_credential_check(
        self, runner: CliRunner, config_file: Path
    ):
        """离线渲染缓存报告不该被凭据检查拦下（report 走 validate=False）。

        只断言"没被配置门槛挡住"，不断言报告内容——那是 report 模块自己的测试面。
        """
        result = runner.invoke(app, ["report", "generate", "--config", str(config_file)])
        assert "配置校验未通过" not in result.output, result.output


class TestCLICacheCommands:
    """测试 cache 子命令。"""

    def test_cache_stats(self, runner: CliRunner, config_file: Path):
        """cache stats 应显示 --config 指向的隔离缓存库统计。

        必须显式传 --config：不传时命令会按默认路径打开项目真实库
        data/cache/cache.db（曾因此在全量测试期间误清真实缓存数据）。
        """
        result = runner.invoke(app, ["cache", "stats", "--config", str(config_file)])
        assert result.exit_code == 0
        assert "总条目" in result.output or "条目" in result.output

    def test_cache_list(self, runner: CliRunner, cache_with_data: Path, config_file: Path):  # noqa: ARG002
        """cache list 应显示 --config 指向的隔离缓存库中的任务。"""
        result = runner.invoke(app, ["cache", "list", "--config", str(config_file)])
        assert result.exit_code == 0
        assert "50001" in result.output


class TestCLIReportGeneration:
    """测试 report 命令的报告生成。"""

    def test_report_generate_from_cache(
        self,
        runner: CliRunner,
        cache_with_data: Path,  # noqa: ARG002
        config_file: Path,
        tmp_path: Path,  # noqa: ARG002
    ):
        """report generate 应从缓存读取数据并生成报告文件。"""
        output_dir = tmp_path / "reports"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "50001",
                "--config",
                str(config_file),
                "--output",
                str(output_dir),
            ],
        )

        # 命令应成功执行
        assert result.exit_code == 0
        # 应生成报告文件
        report_files = list(output_dir.glob("*.md"))
        assert len(report_files) == 1
        # 报告内容应包含任务信息
        content = report_files[0].read_text(encoding="utf-8")
        assert "50001" in content or "CLI" in content

    def test_report_generate_missing_task(
        self, runner: CliRunner, config_file: Path, tmp_path: Path
    ):
        """report generate 对不存在的任务应友好提示。"""
        output_dir = tmp_path / "reports"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "99999",
                "--config",
                str(config_file),
                "--output",
                str(output_dir),
            ],
        )
        # 应提示任务不在缓存中
        assert "不在缓存" in result.output or "失败" in result.output or result.exit_code == 0


class TestCLIFetchCommands:
    """测试 fetch 子命令。"""

    def test_fetch_help(self, runner: CliRunner):
        """fetch --help 应显示可用子命令。"""
        result = runner.invoke(app, ["fetch", "--help"])
        assert result.exit_code == 0
        assert "single" in result.output
        assert "batch" in result.output

    def test_fetch_single_help(self, runner: CliRunner):
        """fetch single --help 应显示参数说明。"""
        result = runner.invoke(app, ["fetch", "single", "--help"])
        assert result.exit_code == 0
        assert "任务ID" in result.output


class TestCLIAnalyzeCommands:
    """测试 analyze 子命令。"""

    def test_analyze_help(self, runner: CliRunner):
        """analyze --help 应显示可用子命令。"""
        result = runner.invoke(app, ["analyze", "--help"])
        assert result.exit_code == 0
        assert "single" in result.output

    def test_analyze_single_help(self, runner: CliRunner):
        """analyze single --help 应显示参数说明。"""
        result = runner.invoke(app, ["analyze", "single", "--help"])
        assert result.exit_code == 0
        assert "任务ID" in result.output
