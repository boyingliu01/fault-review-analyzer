import gc
import os
from datetime import datetime

import pytest

# --- mock 路径守卫（常驻化，2026-10-10）---
# CI 上自动启用，本机可用 MOCK_PATH_GUARD=1 显式开启（见 tests/mock_path_guard.py）。
# conftest 在 xdist 主进程与每个 worker 都会 import，此处安装即可全覆盖；
# install() 幂等，重复 import 不会多层包装。本地默认关闭：守卫曾被用于
# 现场抓捕（-p 独立加载），常驻面收窄到 CI 是审计报告 §六.5 的裁定。
if os.environ.get("CI") or os.environ.get("MOCK_PATH_GUARD") == "1":
    from tests.mock_path_guard import install as _install_mock_path_guard

    _install_mock_path_guard()

from src.api.models import CommitInfo, DevelopmentInfo, ProductionInfo, TaskInfo
from src.config.manager import ConfigManager
from src.preprocessor.processor import DataPreprocessor

# Disable .env file loading globally for all tests to prevent env leakage.
# Production code leaves LOAD_ENV_FILE=True; tests flip it off.
ConfigManager.LOAD_ENV_FILE = False
# 同样关掉"无参构造时兜底读仓库根 config/config.yaml"（改造方案 M5-3 新增）。
# 不加这行，所有 `ConfigManager()` 无参构造的测试都会被动跟着本机那份
# 在库配置文件走（provider/model/min_cluster_size/Delphi 开关……），
# 测试断言就不再只反映 pydantic 默认值。需要测这条兜底路径的用例
# （tests/config/test_default_config_sources.py）自己翻回 True。
ConfigManager.LOAD_DEFAULT_CONFIG = False

# All env vars that ConfigManager._apply_env_overrides() reads
_CONFIG_ENV_VARS = [
    "API_BASE_URL",
    "API_TIMEOUT",
    "API_RETRY",
    "DEVCLOUD_TOKEN",
    # 无 LLM_PROVIDER（#28）：LLMConfig.provider 已删，_apply_env_overrides 不再读它。
    # 从本清单移除是必要的——留着会让人以为"这个 env 还有人读"。
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "LLM_BASE_URL",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_MODEL",
    "EMBEDDING_API_KEY",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_BATCH_SIZE",
    "CLUSTERING_ALGORITHM",
    "CLUSTERING_MIN_CLUSTER_SIZE",
    "CLUSTERING_MIN_SAMPLES",
    "CLUSTERING_METRIC",
    "CACHE_ENABLED",
    "CACHE_TTL",
    "CACHE_STORAGE",
    "CACHE_DB_PATH",
    "RULES_BUILTIN_ENABLED",
    "OUTPUT_FORMAT",
    "OUTPUT_DIRECTORY",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LOG_FILE",
]


@pytest.fixture(autouse=True)
def _isolate_config_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear all config-related env vars before each test to prevent .env leakage.

    e2e 用例是**有意**的例外：#27 让 `POST /analyze` 这类端点走 fail-closed
    云门禁，而这条 autouse 会把 `DEVCLOUD_TOKEN`/`API_BASE_URL` 从**每一个**测试
    的环境里删掉 ⇒ 真实 e2e 面结构上必然拿到 503，整条链路与"内网通不通、
    令牌有效无效"无关（2026-10-05 实测：9 failed 全是这个形状）。
    """
    if request.node.get_closest_marker("e2e"):
        return
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def clean_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式索取"宿主配置环境不得干扰本测试"的用例用它（清单只有一个事实源）。

    存在的理由：e2e 用例已从上面那条 autouse 清理中豁免（#59），于是"环境里没有
    凭据 / 没有 `API_TIMEOUT`"这类**前提**必须自己声明，否则会静默变成
    "看这台机器恰好配了什么"——实测两条 `*_without_credentials_prints_checklist`
    在有真令牌的机器上直接打出了真实请求，`config set api.timeout 0` 也被
    `.env` 的 `API_TIMEOUT=30` 顶掉而不再报错。
    """
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def temp_dir(tmp_path):
    yield tmp_path
    gc.collect()


@pytest.fixture
def preprocessor():
    return DataPreprocessor()


@pytest.fixture
def sample_task():
    return TaskInfo(
        task_id=12345,
        title="SQL查询导致OOM",
        description="生产环境执行大表查询时发生内存溢出",
        status="resolved",
        priority="high",
        create_time=datetime(2024, 1, 15, 10, 0, 0),
        resolve_time=datetime(2024, 1, 15, 12, 0, 0),
        development=DevelopmentInfo(
            commits=[
                CommitInfo(
                    commit_id="abc123",
                    message="添加查询功能",
                    author="developer",
                    time=datetime(2024, 1, 15, 9, 0, 0),
                    changes=["src/query.py", "src/db.py"],
                )
            ]
        ),
        production=ProductionInfo(
            incident_time=datetime(2024, 1, 15, 11, 30, 0),
            symptoms="内存使用率达到98%",
            logs=["ERROR: OutOfMemoryError"],
            stack_traces=["java.lang.OutOfMemoryError"],
            resolution="优化SQL查询",
        ),
    )


@pytest.fixture
def sample_task_data():
    return {
        "task_id": 12345,
        "title": "SQL查询导致OOM",
        "description": "生产环境执行大表查询时发生内存溢出",
        "status": "resolved",
        "priority": "high",
        "create_time": "2024-01-15T10:00:00",
        "resolve_time": "2024-01-15T12:00:00",
        "development": {
            "commits": [
                {
                    "commit_id": "abc123",
                    "message": "添加查询功能",
                    "time": "2024-01-15T09:00:00",
                    "changes": ["src/query.py", "src/db.py"],
                }
            ]
        },
        "production": {
            "incident_time": "2024-01-15T11:30:00",
            "symptoms": "内存使用率达到98%",
            "logs": ["ERROR: OutOfMemoryError", "Query execution timeout"],
            "stack_traces": ["java.lang.OutOfMemoryError at QueryExecutor.execute"],
            "resolution": "优化SQL查询，添加分页",
        },
    }
