"""#27：API 服务面的配置校验分级（端点分级 + 部署声明）。

## 缺口

`src/api/dependencies.py::get_config_manager()` 过去只 `return ConfigManager()`，
从不 `load()`；路由只用 `manager.get_config()`（走 pydantic 构造，**不经**
`ConfigValidator`）。于是缺 `DEVCLOUD_TOKEN` 时服务照常起来，问题拖到首个请求
真正用到 `api.api_key` 才以某个下游异常的形状暴露。

⚠️ 缺口的性质是"**错误暴露太晚 + 各入口口径不一致**"，不是数据外泄——外送公网那条
硬不变量由 `src/analyzer/llm_provider.py` 在构造点拦住。

## 本文件锁什么

三个 AC 分支各自的可判假形态：

1. **端点分级**：`/analyze`、`/analyze/batch`、`POST /clusters` 在缺凭据时返回
   可理解的 503（含缺失的环境变量名）；`/health`、`GET /clusters`、`/clusters/{id}`、
   `/reports/{id}` 在**同样缺凭据**的环境下仍可用。
2. **部署声明**：`create_app(validate_config=True)` 时启动阶段拒绝启动并列出清单；
   默认 `False` 时启动不受影响（这是 30+ 个 API 测试能继续用无凭据 `create_app()`
   的前提，也是"不搞 lifespan 一刀切"的落地形态）。
3. **不在 lifespan 一刀切**：显式断言默认构造的 app **不带**该声明。

判据刻意分成"配置取值 ↔ 实际行为"两侧：既断言配了 True 真的拒启动，也断言默认
False 真的不校验——只测一侧会让"永远校验"或"永远不校验"都变绿。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.api.dependencies import (
    CLOUD_CONFIG_ERROR,
    _required_env_from_errors,
    get_cloud_config_manager,
    get_config_manager,
)
from src.api.server import create_app
from src.config.manager import ConfigManager, ConfigValidationError

if TYPE_CHECKING:
    from collections.abc import Iterator


def _detail_envelope(error: HTTPException) -> dict[str, Any]:
    """把 503 的 `detail` 收成 dict，并**当场断言它真是 dict**。

    `HTTPException.detail` 的注解是 `str | None`，而本仓 #27 有意往里塞结构化信封
    （`error` / `message` / `required_env`）——直接下标既过不了 mypy，也放过了
    "detail 退化成一句话"这种真实回归（那正是调用方再也分不开'服务没配好'与
    '这次分析失败'的形状）。所以收窄与断言是同一件事。
    """
    assert isinstance(error.detail, dict), (
        f"503 的 detail 必须是结构化信封，实际是 {type(error.detail).__name__}: {error.detail!r}"
    )
    return error.detail


#: 会让 `api` 段校验失败的环境（清空 base_url / api_key / path_prefix 的来源）。
_CREDENTIALLESS = ("DEVCLOUD_ACCESS_TOKEN", "DEVCLOUD_TOKEN", "API_BASE_URL")


@pytest.fixture
def no_cloud_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:
    """把进程置于"没有任何内部平台凭据"的状态，并确保不读仓库那份 config.yaml。

    两个都要做：`DEVCLOUD_TOKEN` 清掉只解决 env 来源，而 `ConfigManager` 默认还会
    兜底读仓库根 `config/config.yaml`（那份文件里 `api.base_url` 是写死的
    `https://platform.example.com`）——只清 env 的话 base_url 仍有值，校验只会报
    缺 api_key 一条，测不出"三件套全缺"。这里用一个**空的**临时配置定向覆盖。
    """
    config_file = tmp_path / "empty_config.yaml"
    config_file.write_text("api:\n  base_url: ''\n  api_key: ''\n  api_path_prefix: ''\n")
    for name in _CREDENTIALLESS:
        monkeypatch.delenv(name, raising=False)

    original_init = ConfigManager.__init__

    def _init(self, *args, **kwargs):
        # 调用方（create_app / 依赖）都不传 config_path，统一钉到空配置
        if not args and not kwargs.get("config_path") and not kwargs.get("config_file"):
            kwargs["config_path"] = config_file
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(ConfigManager, "__init__", _init)
    # 聚类路由读的是模块级可变状态 `_cluster_cache`，`tests/api/routes/test_clusters.py`
    # 与 `tests/api/test_gap_fixes.py` 都会直接改写它。本文件断言
    # `total_clusters == 0`，若不隔离，全量跑时会读到别的测试残留的缓存而偶发失败。
    # 这里显式钉成空缓存（这才是"没有云凭据的空系统"应有的状态）。
    import src.api.routes.clusters as cluster_routes

    monkeypatch.setattr(cluster_routes, "_cluster_cache", {})
    yield


@pytest.fixture
def credentialed(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:
    """配置齐备的环境（供"配好了就该放行"的反向断言使用）。"""
    config_file = tmp_path / "ok_config.yaml"
    config_file.write_text(
        "api:\n"
        "  base_url: 'https://dev.example.com'\n"
        "  api_key: 'token'\n"
        "  api_path_prefix: '/rpc/v3/work-item'\n"
        "cache:\n  enabled: true\n  storage: sqlite\n  db_path: './data/cache.db'\n"
    )
    original_init = ConfigManager.__init__

    def _init(self, *args, **kwargs):
        if not args and not kwargs.get("config_path") and not kwargs.get("config_file"):
            kwargs["config_path"] = config_file
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(ConfigManager, "__init__", _init)
    yield


class TestDependencyTiering:
    """两个依赖函数的口径差别：只读不校验，碰云则校验。"""

    def test_readonly_dependency_tolerates_missing_credentials(self, no_cloud_credentials):
        """`get_config_manager()` 必须能在无凭据时返回 manager。

        若有人把它改成 fail-closed 的 `load()`（被否掉的方案 ②），这条会红：
        只读端点会被误伤。首版实现还踩了另一个坑——`return manager.load(...)`
        返回的是 `AppConfig`，而路由要的是有 `.get_config()` 的 `ConfigManager`，
        所以这里连类型一起锁。
        """
        manager = get_config_manager()

        assert isinstance(manager, ConfigManager)
        # 路由真的这么用：`config_manager.get_config()`（dependencies 的返回值必须支持）
        assert manager.get_config().api.api_key == ""

    def test_readonly_dependency_return_type_supports_get_config(self, no_cloud_credentials):
        """回归位：返回类型必须支持 `.get_config()`——路由签名依赖它。

        把 `return ConfigManager()` 误写成 `return ConfigManager().load(...)`
        会让**所有**只读端点挂在 AttributeError 上（首版实测）。
        """
        manager = get_config_manager()

        assert callable(getattr(manager, "get_config", None))

    def test_cloud_dependency_rejects_missing_credentials(self, no_cloud_credentials):
        """`get_cloud_config_manager()` 在缺凭据时必须抛 503（不是 500）。"""
        with pytest.raises(HTTPException) as exc:
            get_cloud_config_manager()

        assert exc.value.status_code == 503
        detail = _detail_envelope(exc.value)
        assert detail["error"] == CLOUD_CONFIG_ERROR
        # AC③：写明缺哪个变量——不能只给一句"配置错误"
        assert "DEVCLOUD_ACCESS_TOKEN" in detail["required_env"]

    def test_cloud_dependency_passes_when_configured(self, credentialed):
        """反向：配置齐备就必须放行，否则这条依赖只是"永远拒绝"。"""
        manager = get_cloud_config_manager()

        assert manager.get_config().api.api_key == "token"

    def test_error_to_env_mapping_covers_the_known_required_items(self):
        """错误文本 → 环境变量名的映射（AC③"写明缺哪个变量"的落点）。"""
        assert _required_env_from_errors(
            [
                "API key is required (设置 DEVCLOUD_ACCESS_TOKEN 环境变量，"
                "兼容旧名 DEVCLOUD_TOKEN；不配则无法访问内部平台)",
                "API base URL is required (设置 API_BASE_URL 环境变量或 config.yaml 的 api.base_url)",
            ]
        ) == ["DEVCLOUD_ACCESS_TOKEN", "API_BASE_URL"]

    def test_error_to_env_mapping_dedupes_and_preserves_order(self):
        assert _required_env_from_errors(
            ["API key is required", "API key is required", "API base URL is required"]
        ) == ["DEVCLOUD_ACCESS_TOKEN", "API_BASE_URL"]

    def test_unknown_error_yields_empty_env_list(self):
        """映射不上时不该瞎猜——返回空列表，`errors` 里仍有原始文本。"""
        assert _required_env_from_errors(["某个全新的校验错误"]) == []


class TestAnalyzeEndpointsFailClosed:
    """真访问内部平台的端点：缺凭据时 503 + 可理解的正文。"""

    def test_analyze_returns_503_with_required_env(self, no_cloud_credentials):
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.post("/analyze", json={"task_id": "123"})

        assert response.status_code == 503
        body = response.json()["detail"]
        assert body["error"] == CLOUD_CONFIG_ERROR
        assert "DEVCLOUD_ACCESS_TOKEN" in body["required_env"]
        assert body["errors"], "待修清单必须原样带给调用方"

    def test_analyze_batch_returns_503(self, no_cloud_credentials):
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.post("/analyze/batch", json={"task_ids": ["1", "2"]})

        assert response.status_code in (422, 503)
        if response.status_code == 503:
            assert response.json()["detail"]["error"] == CLOUD_CONFIG_ERROR

    def test_post_clusters_returns_503(self, no_cloud_credentials):
        """`POST /clusters/analyze` 会 `run_clustering`（拉内部平台 + 向量化），因此同档。"""
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.post("/clusters/analyze", json=[1, 2])

        assert response.status_code == 503
        assert response.json()["detail"]["error"] == CLOUD_CONFIG_ERROR

    def test_503_message_mentions_readonly_endpoints_still_work(self, no_cloud_credentials):
        """错误正文要能让人知道"服务没全挂"——否则运维会以为整机不可用。"""
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.post("/analyze", json={"task_id": "123"})

        assert "/health" in response.json()["detail"]["message"]


class TestReadOnlyEndpointsSurviveWithoutCredentials:
    """AC④：`/health`、`/clusters` 在无云凭据时仍必须可用。"""

    def test_health_is_available(self, no_cloud_credentials):
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.get("/health")

        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    def test_clusters_list_is_available(self, no_cloud_credentials):
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.get("/clusters")

        assert response.status_code == 200
        assert response.json()["total_clusters"] == 0

    def test_cluster_detail_404_not_503_without_credentials(self, no_cloud_credentials):
        """查不到的簇是**业务** 404，不是"服务没配好"的 503——两者不能混。"""
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.get("/clusters/999")

        assert response.status_code == 404

    def test_reports_endpoint_does_not_503_on_config(self, no_cloud_credentials):
        """`/reports/{id}` 只读已落盘结果，配置缺失导致的失败不该是 503。

        这里只断言"不是 503 配置错误"：报告本身可能因缓存缺失而 404/500，
        但**不该**被配置门挡在门外。
        """
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.get("/reports/12345?format=json")

        assert response.status_code != 503 or (
            response.json().get("detail", {}).get("error") != CLOUD_CONFIG_ERROR
        )

    def test_task_result_endpoint_is_not_config_gated(self, no_cloud_credentials):
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)
        client = TestClient(app)

        response = client.get("/tasks/12345/result")

        assert response.status_code != 503 or (
            response.json().get("detail", {}).get("error") != CLOUD_CONFIG_ERROR
        )


class TestDeploymentDeclaration:
    """AC②：`create_app(validate_config=...)` 是显式部署声明。"""

    def test_default_is_no_startup_validation(self):
        """默认 False——30+ 个 API 测试靠这条继续用无凭据 `create_app()`。

        这也是 #27 明确否掉"lifespan 一刀切"的落地形态：默认值即"不校验"。
        """
        app = create_app()

        assert app.state.validate_config_on_startup is False

    def test_explicit_true_is_recorded(self):
        app = create_app(validate_config=True)

        assert app.state.validate_config_on_startup is True

    def test_main_entrypoint_declares_true(self):
        """生产入口必须传 True——否则"拒绝启动"这条 AC 永远不生效。

        文本锁而不是行为锁：`main()` 会真的 `uvicorn.run(...)`，
        起不了真服务就判不了行为。锁的是"那一行参数还在"。
        """
        from pathlib import Path

        import src.api.server as server_module

        source = Path(server_module.__file__).read_text(encoding="utf-8")
        main_body = source.split("def main()", 1)[1]
        assert "validate_config=True" in main_body, (
            "src/api/server.py::main() 必须显式声明 validate_config=True"
        )

    def test_startup_validation_rejects_missing_credentials(self, no_cloud_credentials):
        """声明 True 且配置不合格 ⇒ 启动阶段拒绝启动，并列出缺失变量。

        `with TestClient(app)` 会跑 lifespan —— 这正是"不在 lifespan 做，
        但要给需要它的部署一个真能用的入口"的分界点。
        """
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True, validate_config=True)

        with pytest.raises(RuntimeError) as exc, TestClient(app):
            pass

        message = str(exc.value)
        assert "拒绝启动" in message
        assert "DEVCLOUD_ACCESS_TOKEN" in message

    def test_startup_validation_passes_when_configured(self, credentialed):
        """反向：配置齐备时声明 True 必须能正常启动（否则它只是个"起不来"开关）。"""
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True, validate_config=True)

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200

    def test_no_startup_validation_means_app_starts_without_credentials(self, no_cloud_credentials):
        """反向的另一半：默认（False）在**同样缺凭据**时启动不受影响。"""
        app = create_app(valid_tokens={"t"}, allow_unauthenticated=True)

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200


class TestValidatorExceptionShape:
    """`get_cloud_config_manager` 的异常处理必须覆盖两类失败。"""

    def test_config_validation_error_is_handled(self, no_cloud_credentials):
        """`ConfigValidationError`（继承 Exception，**不是** ValueError 子类）。"""
        import pytest as _pytest

        with _pytest.raises(Exception) as exc:
            get_cloud_config_manager()
        assert getattr(exc.value, "status_code", None) == 503

    def test_value_error_from_pydantic_is_handled(self, monkeypatch):
        """字段级脏值由 pydantic 直抛 `ValueError`——同样要变成可理解的 503。

        否则 `LLM_TEMPERATURE=not-a-number` 这类会让端点炸出 500 泛化错误。
        """

        def _boom(self, validate: bool = True):
            raise ValueError("temperature must be within [0, 1]")

        monkeypatch.setattr(ConfigManager, "load", _boom)

        with pytest.raises(HTTPException) as exc:
            get_cloud_config_manager()

        assert exc.value.status_code == 503
        assert _detail_envelope(exc.value)["error"] == CLOUD_CONFIG_ERROR

    def test_config_validation_error_carries_errors_list(self, no_cloud_credentials):
        """直接确认底层抛的是 `ConfigValidationError`（而非被 pydantic 提前拦掉）。"""
        with pytest.raises(ConfigValidationError) as exc:
            ConfigManager().load()
        assert exc.value.errors


class TestOverrideSurfaceTracksTiering:
    """#27 拆出第二档依赖后，**消费者侧的覆盖面必须跟着走**（#59 真跑 e2e 暴露）。

    病灶实测：`tests/e2e/api/test_user_workflows.py` 的 fixture 只覆盖
    `get_config_manager`，而 `/analyze` 早已改吃 `get_cloud_config_manager`
    ⇒ 那组用例预填的假缓存根本没被用上，请求打到了真实内部平台（假单号必然不存在，
    于是 5 条用例红）。离线判据看不见它，因为只有真端点才会把"覆盖失效"暴露成
    `单号不存在`。本类把这件事变成结构上可判假：
    **配置依赖的清单**与**消费者覆盖的清单**任何一方增长而未同步，即红。
    """

    REPO_ROOT = Path(__file__).resolve().parents[2]

    @staticmethod
    def _config_dependencies() -> set[str]:
        """`src/api/dependencies.py` 里所有"返回 ConfigManager"的依赖函数名。"""
        import src.api.dependencies as deps

        return {
            name
            for name, obj in vars(deps).items()
            if callable(obj)
            and getattr(obj, "__module__", "") == deps.__name__
            and getattr(obj, "__annotations__", {}).get("return")
            in ("ConfigManager", ConfigManager)
        }

    def test_tier_list_is_the_known_two(self):
        """新增第三档（例如"只读但要 LLM 凭据"）必须同时更新消费者覆盖面。"""
        assert self._config_dependencies() == {"get_config_manager", "get_cloud_config_manager"}

    @pytest.mark.parametrize(
        "consumer",
        ["tests/e2e/api/test_user_workflows.py"],
    )
    def test_every_config_dependency_is_overridden_by_consumer(self, consumer: str):
        text = (self.REPO_ROOT / consumer).read_text(encoding="utf-8")
        overridden = set(re.findall(r"dependency_overrides\[(\w+)\]", text))
        missing = self._config_dependencies() - overridden
        assert not missing, (
            f"{consumer} 没有覆盖 {sorted(missing)}："
            "被路由实际使用的配置依赖未覆盖 ⇒ 用例静默读到真实配置（真外呼），"
            "而不是测试预填的隔离环境"
        )
