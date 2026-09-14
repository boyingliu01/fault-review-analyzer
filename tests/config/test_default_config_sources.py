"""配置来源解析的回归测试（改造方案 M5-3）：默认配置文件候选 + .env 解析口径。

M5-3 之前的状态是：`ConfigManager()` 无参构造把 config_path 恒置 None，
`DEFAULT_CONFIG_CANDIDATES` 全仓零读者；`.env` 只按 `Path.cwd()` 找、且用
`override=True` 注入。两种毛病都属于"配置写了但不生效"，所以这里测的是
**来源解析**本身（谁优先、谁会覆盖谁），取值正确性由
`test_repo_config_contract.py` 负责。
"""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from src.api import server
from src.config import manager as manager_module
from src.config.manager import REPO_ROOT, ConfigManager


@pytest.fixture
def repo_root(tmp_path, monkeypatch):
    """把仓库根指向临时目录，并让默认候选与之一致，返回该目录。

    `DEFAULT_CONFIG_CANDIDATES` 是类定义时算好的元组，单改 `REPO_ROOT` 影响不到
    它（`_load_env_file` 读的是模块全局，改 `REPO_ROOT` 就够），所以这里两处都钉。
    """
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    monkeypatch.setattr(manager_module, "REPO_ROOT", root)
    monkeypatch.setattr(
        ConfigManager,
        "DEFAULT_CONFIG_CANDIDATES",
        (root / "config" / "config.yaml", Path("config/config.yaml")),
    )
    return root


@pytest.fixture
def other_cwd(tmp_path, monkeypatch):
    """把工作目录切到与仓库根不同的临时目录，返回它（用来验证优先级不靠巧合）。"""
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    return cwd


def _unset_but_recoverable(monkeypatch, *names: str) -> None:
    """让 `names` 在本用例期间处于"未设置"，结束后恢复原值。

    必须先登记再删除：`load_dotenv` 直接写 `os.environ`，不受 monkeypatch 追踪，
    不登记就会把值泄漏给后续用例（本文件测的正是这条注入链，泄漏等于自证失效）。
    同时"未设置"是断言的前提——残留值会被 `override=False` 挡住，测试就会假绿。
    """
    for name in names:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name, raising=False)


class TestDefaultConfigFallback:
    """无参构造兜底到在库配置文件。"""

    def test_candidates_start_with_the_repo_root_config(self):
        """常量本身：第一候选必须是仓库根那份，第二才是 cwd 相对路径。"""
        assert ConfigManager.DEFAULT_CONFIG_CANDIDATES[0] == REPO_ROOT / "config" / "config.yaml"
        assert ConfigManager.DEFAULT_CONFIG_CANDIDATES[1] == Path("config/config.yaml")

    def test_no_arg_constructor_picks_the_repo_config(self, repo_root, other_cwd, monkeypatch):
        """仓库根 config/config.yaml 存在时，无参构造就必须读到它。"""
        repo_config = repo_root / "config" / "config.yaml"
        repo_config.write_text("api:\n  base_url: https://from-repo.example\n", encoding="utf-8")
        # cwd 放一份不同值的同名文件：只有两处的值不同，才能证明"读到了哪一份"
        (other_cwd / "config").mkdir()
        (other_cwd / "config" / "config.yaml").write_text(
            "api:\n  base_url: https://from-cwd.example\n", encoding="utf-8"
        )
        monkeypatch.setattr(ConfigManager, "LOAD_DEFAULT_CONFIG", True)

        manager = ConfigManager()

        assert manager.config_path == repo_config
        assert manager.get("api.base_url") == "https://from-repo.example"

    def test_falls_back_to_cwd_candidate(self, repo_root, other_cwd, monkeypatch):
        """仓库根没有配置文件时，退到 cwd 候选（安装态/从子目录启动的场景）。"""
        (other_cwd / "config").mkdir()
        (other_cwd / "config" / "config.yaml").write_text(
            "api:\n  base_url: https://from-cwd.example\n", encoding="utf-8"
        )
        monkeypatch.setattr(ConfigManager, "LOAD_DEFAULT_CONFIG", True)

        manager = ConfigManager()

        assert manager.get("api.base_url") == "https://from-cwd.example"

    def test_flag_off_keeps_config_path_none(self, repo_root, monkeypatch):
        """关掉开关就不该读任何文件——tests/conftest.py 依赖这条隔离口径。"""
        (repo_root / "config" / "config.yaml").write_text(
            "api:\n  base_url: https://from-repo.example\n", encoding="utf-8"
        )
        monkeypatch.setattr(ConfigManager, "LOAD_DEFAULT_CONFIG", False)

        assert ConfigManager().config_path is None

    def test_explicit_path_is_not_overridden_by_the_default(self, repo_root, monkeypatch):
        """显式传路径时默认候选不得插手（否则 `-c` 会被在库配置悄悄换掉）。"""
        explicit = repo_root / "mine.yaml"
        explicit.write_text("api:\n  base_url: https://explicit.example\n", encoding="utf-8")
        (repo_root / "config" / "config.yaml").write_text(
            "api:\n  base_url: https://from-repo.example\n", encoding="utf-8"
        )
        monkeypatch.setattr(ConfigManager, "LOAD_DEFAULT_CONFIG", True)

        manager = ConfigManager(explicit)

        assert manager.config_path == explicit
        assert manager.get("api.base_url") == "https://explicit.example"


class TestEnvFileResolution:
    """.env 的候选顺序与覆盖方向。"""

    def test_repo_root_wins_over_cwd(self, repo_root, other_cwd, monkeypatch):
        """两处都有 .env 时取仓库根那份——配置文件与 .env 用同一优先级。"""
        (repo_root / ".env").write_text("CACHE_TTL=111\n", encoding="utf-8")
        (other_cwd / ".env").write_text("CACHE_TTL=222\n", encoding="utf-8")
        _unset_but_recoverable(monkeypatch, "CACHE_TTL")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        ConfigManager.load_env_for_entrypoint()

        assert os.environ["CACHE_TTL"] == "111"

    def test_real_environment_wins_over_the_file(self, repo_root, monkeypatch):
        """已导出的环境变量优先于 .env——"环境变量是唯一事实源"的落点。"""
        (repo_root / ".env").write_text("CACHE_TTL=111\n", encoding="utf-8")
        monkeypatch.setenv("CACHE_TTL", "999")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        ConfigManager.load_env_for_entrypoint()

        assert os.environ["CACHE_TTL"] == "999"

    def test_gate_off_skips_loading(self, repo_root, monkeypatch):
        """LOAD_ENV_FILE=False（测试默认）时不得碰 os.environ。"""
        (repo_root / ".env").write_text("CACHE_TTL=111\n", encoding="utf-8")
        _unset_but_recoverable(monkeypatch, "CACHE_TTL")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", False)

        ConfigManager.load_env_for_entrypoint()

        assert "CACHE_TTL" not in os.environ

    def test_missing_env_file_is_not_an_error(self, repo_root, monkeypatch):
        """没有 .env 就该静默通过（新环境 / CI 上这是常态）。"""
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        ConfigManager.load_env_for_entrypoint()  # 不抛异常即为通过

    def test_manager_load_shares_the_same_resolution(self, repo_root, monkeypatch):
        """`load()` 里的 env 注入与入口用的 `_load_env_file` 是同一份实现，不双写。"""
        (repo_root / ".env").write_text("API_TIMEOUT=42\n", encoding="utf-8")
        _unset_but_recoverable(monkeypatch, "API_TIMEOUT")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        config = ConfigManager().load(validate=False)

        assert config.api.timeout == 42


class TestApiServerEntrypointBootstrapsEnv:
    """`python -m src.api.server` 读的 API_* 开关不在 AppConfig 里，得自己引导 .env。"""

    def test_main_honours_a_port_declared_only_in_env(self, repo_root, monkeypatch):
        """只在 `.env` 里写 API_PORT，main() 就该监听那个端口——此前这条链路是断的。"""
        (repo_root / ".env").write_text("API_PORT=9123\n", encoding="utf-8")
        _unset_but_recoverable(monkeypatch, "API_PORT", "API_HOST", "API_ACCESS_LOG")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        with (
            patch("src.api.server.create_app"),
            patch("uvicorn.run") as mock_run,
        ):
            server.main()

        assert mock_run.call_args.kwargs["port"] == 9123

    def test_bootstrap_injects_but_does_not_validate(self, repo_root, monkeypatch):
        """引导 .env 只做注入，不在入口重复做配置校验（校验口径归 load() 一处）。"""
        (repo_root / ".env").write_text("LLM_TEMPERATURE=not-a-number\n", encoding="utf-8")
        _unset_but_recoverable(monkeypatch, "LLM_TEMPERATURE", "API_PORT")
        monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", True)

        with patch("src.api.server.create_app"), patch("uvicorn.run"):
            server.main()  # 脏值不该让这个入口起不来

        assert os.environ["LLM_TEMPERATURE"] == "not-a-number"
