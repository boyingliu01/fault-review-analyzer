"""仓库根 config/config.yaml 的契约测试（改造方案 M5-3）。

M5-3 之前 `ConfigManager()` 无参构造的 config_path 恒为 None，
`DEFAULT_CONFIG_CANDIDATES` 全仓零读者——那套策展配置（Delphi 复核开关、
provider/model、min_cluster_size、temperature）**从来没被 load() 读过**，
于是也没人验证过它是否合法。接线之后它第一次真正进入执行路径，本文件把
"这份文件配得对"变成可回归检查的事实，而不是靠运气。
"""

import pytest

from src.config.manager import REPO_ROOT, ConfigManager

CONFIG_YAML = REPO_ROOT / "config" / "config.yaml"


@pytest.fixture
def repo_manager() -> ConfigManager:
    """指向仓库根那份在库配置的管理器（不读 .env，凭据由用例自己注入）。"""
    assert CONFIG_YAML.is_file(), f"仓库配置文件缺失: {CONFIG_YAML}"
    return ConfigManager(CONFIG_YAML)


class TestRepoConfigContract:
    def test_repo_config_is_valid_when_fully_credentialed(self, repo_manager, monkeypatch):
        """三套凭据齐备时，在库配置必须整体通过两层校验。

        首跑就抓到一处误判：config.yaml 省略了 `cache.db_path`，其值由
        `CacheConfig` 的字段默认值提供，而校验器当时只看未填默认值的原始
        dict，会把这份合法配置判成非法。
        """
        monkeypatch.setenv("DEVCLOUD_TOKEN", "test-token")
        monkeypatch.setenv("LLM_API_KEY", "test-llm-key")
        monkeypatch.setenv("EMBEDDING_API_KEY", "test-embedding-key")

        is_valid, errors = repo_manager.validate()
        assert is_valid, f"config/config.yaml 应通过校验，实际报错: {errors}"

    def test_repo_config_is_valid_for_rules_only_mode(self, repo_manager, monkeypatch):
        """只给研发云凭据、LLM/embedding 留空 = 纯规则模式，同样必须合法。

        这是"可选能力不能被校验成硬要求"的回归位；若哪天有人把 llm 段
        改成无条件必填，本用例会先挂。
        """
        monkeypatch.setenv("DEVCLOUD_TOKEN", "test-token")

        is_valid, errors = repo_manager.validate()
        assert is_valid, f"纯规则模式是合法配置，实际报错: {errors}"

    def test_repo_config_carrying_llm_key_without_base_url_would_fail(
        self, repo_manager, monkeypatch
    ):
        """在库配置的 llm 段带 base_url，所以"有 key 无端点"这道检查不会误伤它。

        反向确认：把 base_url 抹掉就必须被拦——说明这道检查对这份文件是
        真的生效，而不是因为字段恰好没进检查路径。
        """
        monkeypatch.setenv("DEVCLOUD_TOKEN", "test-token")
        monkeypatch.setenv("LLM_API_KEY", "test-llm-key")
        monkeypatch.setenv("EMBEDDING_API_KEY", "test-embedding-key")
        monkeypatch.setenv("LLM_BASE_URL", "")

        is_valid, errors = repo_manager.validate()
        assert is_valid is False
        assert any("LLM base URL is required" in err for err in errors)

    def test_loaded_values_match_the_curated_file(self, repo_manager, monkeypatch):
        """抽查几个"曾经根本不生效"的关键值，确认它们真的流到了 AppConfig。"""
        monkeypatch.setenv("DEVCLOUD_TOKEN", "test-token")
        config = repo_manager.load()

        # 断言的是 config.yaml 里写死、且与 pydantic 默认值**不同**的项：
        # 只有这种差异才能区分"读到文件了"和"读到了个寂寞"。
        #
        # ⚠️ llm.model 已从这条抽查里**移出**：2026-10-27 把 config.yaml 与
        # pydantic 默认值都改成 local-qwen3.8-27b 后，二者相同 ⇒ 断言它无法再
        # 区分"读到文件"与"用了默认值"，留着会变成一条永真的假测试。
        # 改由下面两项承担同一个证明义务（均为实测确认与默认值不同者）：
        assert config.llm.base_url == "https://lab.iwhalecloud.com/gpt-proxy"  # 默认 ""
        assert config.embedding.provider == "whalecloud"  # 默认 "local"
        assert config.llm.temperature == 0.1  # 默认曾写 0.2
        assert config.clustering.min_cluster_size == 2  # 默认 5
        assert config.clustering.min_samples == 1  # 默认 3
        assert config.review.enabled is True  # 默认 False
        assert config.review.conclusion_review.enabled is False  # 灰度显式关闭
        assert config.rules.custom_paths == ["./data/rules/custom/"]  # 默认 []

    def test_no_credentials_leak_into_the_tracked_file(self):
        """在库配置里的凭据必须全是空串——它有凭据就会随仓库分发。

        AGENTS.md 明确点过这个坑：config/config.yaml 被 .gitignore 模式覆盖
        却**仍在版本库内**（规则生效前就提交了），所以"忽略规则会保护你"
        在这里不成立，只能靠这条测试守着。
        """
        repo_manager = ConfigManager(CONFIG_YAML)
        config = repo_manager.load(validate=False)

        assert config.api.api_key == "", "api.api_key 必须留空，凭据只能走 DEVCLOUD_TOKEN"
        assert config.llm.api_key == "", "llm.api_key 必须留空，凭据只能走 LLM_API_KEY"
        assert config.embedding.api_key == "", (
            "embedding.api_key 必须留空，凭据只能走 EMBEDDING_API_KEY"
        )
