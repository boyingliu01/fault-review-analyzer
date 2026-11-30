import gc
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.api.models import CommitInfo, DevelopmentInfo, ProductionInfo, TaskInfo
from src.config.manager import ConfigManager
from src.preprocessor.processor import DataPreprocessor
from tests.pytest_basetemp_guard import validate_basetemp

# --- 夹具 git 配置隔离（2026-11-18）---
# 宿主全局 core.fsmonitor=true 曾让一次全量跑在 207 个夹具仓里各起一个长驻
# fsmonitor 守护进程（共 379 个）。测试进程及其子进程统一改读仓库内的测试专用
# gitconfig，宿主全局配置（fsmonitor / hooksPath / 提交身份）不再注入夹具仓。
# 放仓库根而不是 tests/：文件名叫 `gitconfig-test` 会被 git 的 TOML 语法高亮
# 匹配成语言 `gitconfig`，放在 tests/ 下会让编辑器把整个测试目录当异类。
_TEST_GITCONFIG = Path(__file__).resolve().parent.parent / "gitconfig-test"
os.environ.setdefault("GIT_CONFIG_GLOBAL", str(_TEST_GITCONFIG))


# --- 仓内 --basetemp 命名守卫（2026-11-16）---
# 仓内 basetemp 只允许固定名（见 tests/pytest_basetemp_guard.py）；换后缀的一轮
# 会留下一份永不清理的临时目录，`.gitignore` 又让它对 git status 隐形。
def pytest_configure(config: pytest.Config) -> None:
    message = validate_basetemp(
        config.option.basetemp,
        cwd=Path.cwd(),
        repo_root=Path(__file__).resolve().parents[1],
    )
    if message:
        raise pytest.UsageError(message)


# --- 子进程文本编码（Windows 中文环境可移植性，2026-11-02）---
# 本测试集会大量起 `python scripts/...` 子进程，并读取它们的中文/emoji 输出。
# Windows 中文环境的默认文本编码是 cp936（与**用哪个 shell 无关**，是 Python
# 解释器按 locale 选的 stdio 编码）：子进程 print('✅') 会当场 UnicodeEncodeError，
# 父进程 `text=True` 又会按 cp936 解 UTF-8 输出 ⇒ 同一套用例只在中文 Windows 红。
# CI 跑的是 ubuntu-latest，所以这条面长期没有判据。这里统一两件事：
#   1. 子进程默认开 UTF-8 模式（setdefault 不覆盖显式设置，CI/Linux 不受影响）；
#   2. 调用方只写了 `text=True` 时补上 UTF-8 解码（等价于显式 `encoding="utf-8"`）。
# 新增子进程调用仍建议显式写 encoding；这一层只兜住"忘了写"的跨平台默认值。
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

_ORIGINAL_SUBPROCESS_RUN = subprocess.run


def _utf8_text_subprocess_run(*args: Any, **kwargs: Any) -> Any:
    wants_text = kwargs.get("text") or kwargs.get("universal_newlines")
    if wants_text and "encoding" not in kwargs:
        kwargs["encoding"] = "utf-8"
        kwargs.setdefault("errors", "replace")
    return _ORIGINAL_SUBPROCESS_RUN(*args, **kwargs)


setattr(subprocess, "run", _utf8_text_subprocess_run)  # noqa: B010 - 需绕过 subprocess.run 的重载签名

# --- mock 路径守卫（常驻化，2026-10-10）---
# CI 上自动启用，本机可用 MOCK_PATH_GUARD=1 显式开启（见 tests/mock_path_guard.py）。
# conftest 在 xdist 主进程与每个 worker 都会 import，此处安装即可全覆盖；
# install() 幂等，重复 import 不会多层包装。本地默认关闭：守卫曾被用于
# 现场抓捕（-p 独立加载），常驻面收窄到 CI 是审计报告 §六.5 的裁定。
if os.environ.get("CI") or os.environ.get("MOCK_PATH_GUARD") == "1":
    from tests.mock_path_guard import install as _install_mock_path_guard

    _install_mock_path_guard()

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
    # #83：图片服务端点与视觉模型。漏掉这两项，宿主 shell 里配了值的机器上
    # `ConfigManager()` 读到的端点/模型会与其他机器不同，图片链路用例随机变红。
    "RDEV_COS_ENDPOINT",
    "VISION_MODEL",
    "DEVCLOUD_TOKEN",
    "DEVCLOUD_ACCESS_TOKEN",
    # 无 LLM_PROVIDER（#28）：LLMConfig.provider 已删，_apply_env_overrides 不再读它。
    # 从本清单移除是必要的——留着会让人以为"这个 env 还有人读"。
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "LLM_BASE_URL",
    "REQUIRE_INTERNAL_MODEL",
    "INTERNAL_MODEL_OWNERS",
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
