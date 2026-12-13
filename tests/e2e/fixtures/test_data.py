"""E2E 测试 fixtures"""

import os
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def env_vars():
    """环境变量 fixture"""
    return {
        "DEVCLOUD_TOKEN": os.getenv("DEVCLOUD_ACCESS_TOKEN") or os.getenv("DEVCLOUD_TOKEN", ""),
        "API_BASE_URL": os.getenv("API_BASE_URL", "https://platform.example.com"),
        "API_PATH_PREFIX": os.getenv(
            "API_PATH_PREFIX", "/portal/ai-gateway/devspace/rpc/v3/work-item"
        ),
        # 无 LLM_PROVIDER（#28）：该字段已删，端点改由 LLM_BASE_URL 决定
        "LLM_BASE_URL": os.getenv("LLM_BASE_URL", ""),
    }


@pytest.fixture(scope="session")
def project_root() -> Path:
    """项目根目录"""
    return Path(__file__).parent.parent.parent


@pytest.fixture(scope="session")
def chroma_persist_dir(project_root: Path) -> Path:
    """Chroma 持久化目录"""
    return project_root / "data" / "chroma"


@pytest.fixture(scope="session")
def test_output_dir(project_root: Path) -> Path:
    """测试输出目录"""
    output = project_root / "output" / "e2e"
    output.mkdir(parents=True, exist_ok=True)
    return output
