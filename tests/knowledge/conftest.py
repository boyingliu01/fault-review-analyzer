"""规范库相关测试的共享夹具与环境判定。

## 两套环境，一套断言

真实规范库是**公司资产**（在公开规范基础上加入公司特有约定），不随公开仓分发。
因此同一批测试要在两种环境下都"有意义地"跑：

| 环境 | 判定 | 内容类断言的去向 |
|---|---|---|
| 有真实库（内部仓 / 开发者本机） | `HAS_REAL_STANDARDS is True` | **真跑** |
| 无真实库（公开仓 CI） | `HAS_REAL_STANDARDS is False` | `skip`，**不是 pass** |

⚠️ 这里的纪律是"**跳过不是绿灯**"。公开仓的 CI 里这些用例显示 `skipped`，
看到它就等于看到"这部分没验证过"；若改成默默通过，等于用假绿掩盖公司资产不在了这件事。
"""

import json
import subprocess
from pathlib import Path

import pytest

from src.knowledge.manager import StandardsManager

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_STANDARDS_DIR = REPO_ROOT / "data" / "standards" / "production"
EXAMPLE_STANDARDS_DIR = REPO_ROOT / "data" / "standards" / "example"


#: 真实规范库是否**随仓库分发**（公开仓里为 False）。
#:
#: 判据刻意用"**已被 git 跟踪**"而不是"文件存在"：开发者本机可能把私有规范库
#: 放在工作区（被 .gitignore 排除），此时文件在、但对公开仓而言它不属于这份代码。
#: 打包、入库、出处清单这些断言问的都是"**分发面**里有没有"，故一律看索引。
#: 两种形态都要能判"有没有真实库"：
#:   · **公开仓 CI**：文件不在（被 .gitignore 排除）→ False
#:   · **开发者本机 / 内部仓**：文件在。此时不论是否被 git 跟踪都应真跑——
#:     开发者把私有库放在工作区（未跟踪）正是预期用法，判 False 会让
#:     185 项用例在本地全部跳过，"本地全绿"变成"本地啥都没测"。
#: **内容测试**用的判据：本地有库文件就真跑（开发者把私有库放工作区是预期用法）。
HAS_REAL_STANDARDS = bool(list(REAL_STANDARDS_DIR.glob("*_standards.json")))

#: **入库测试**用的判据：库必须被 git 跟踪（打包/出处清单问的是"分发面里有没有"）。
#: 与上一条分开是必要的：本地有库但未跟踪时，"内容能读"成立而"会被打包"不成立，
#: 用同一个布尔值会让其中一类用例给出错误结论。
HAS_TRACKED_STANDARDS = (
    subprocess.run(
        ["git", "ls-files", "--error-unmatch", "data/standards/production"],
        cwd=REPO_ROOT,
        capture_output=True,
    ).returncode
    == 0
)

#: 入库类断言被跳过时的原因（与内容类分开，读者能区分"没库"与"库没入库"）。
SKIP_REASON_NOT_TRACKED = (
    "规范库在工作区但未被 git 跟踪（公开仓的预期形态）："
    '"会被打进 wheel"这类断言不适用。内部仓会执行本用例。'
)

#: 跳过原因。文案里写清"为什么跳过"与"怎么补上"，避免读者以为是被遗漏了。
SKIP_REASON_REAL_STANDARDS = (
    "需要真实规范库（公司资产，不随公开仓分发）。"
    "内部仓或放入 data/standards/production/ 后本用例会自动执行。"
)


def require_real_standards() -> None:
    """前置条件：没有真实规范库就跳过（**不是**通过）。"""
    if not HAS_REAL_STANDARDS:
        pytest.skip(SKIP_REASON_REAL_STANDARDS)


@pytest.fixture
def real_standards_required() -> None:
    """函数式写法：`def test_x(real_standards_required): ...`。"""
    require_real_standards()


@pytest.fixture
def example_standards_dir() -> Path:
    """公开仓里始终可用的合成规范库目录。"""
    return EXAMPLE_STANDARDS_DIR


def _java_standards_payload() -> dict:
    """java_coding 规范样例：两条规则，其中一条带 examples。"""
    return {
        "version": "1.0",
        "category": "java_coding",
        "name": "Java编码规范",
        "description": "Java代码开发规范",
        "rules": [
            {
                "id": "JAVA-001",
                "category": "代码规范",
                "subcategory": "异常处理",
                "title": "禁止捕获异常后不做任何处理",
                "content": "捕获异常后必须进行处理",
                "level": "强制",
                "code": "J000001",
                "examples": ["try { ... } catch (Exception e) { }"],
            },
            {
                "id": "JAVA-002",
                "category": "代码规范",
                "subcategory": "资源管理",
                "title": "数据库连接必须正确关闭",
                "content": "使用完数据库连接后必须关闭",
                "level": "强制",
                "code": "J000002",
                "examples": [],
            },
        ],
    }


def _database_standards_payload() -> dict:
    """database_design 规范样例：一条无 examples 的规则。"""
    return {
        "version": "1.0",
        "category": "database_design",
        "name": "数据库设计规范",
        "description": "数据库设计和开发规范",
        "rules": [
            {
                "id": "DB-001",
                "category": "设计规范",
                "subcategory": "索引设计",
                "title": "禁止使用函数索引",
                "content": "不建议在索引列上使用函数",
                "level": "强制",
                "code": "D000001",
                "examples": [],
            }
        ],
    }


def _write_mock_standards(standards_dir: Path) -> None:
    """把两份样例规范写进 mock 目录。"""
    # 显式 UTF-8：产品侧读规范库固定 encoding="utf-8"，夹具按默认 locale（中文
    # Windows 是 cp936）写会造出"生产者 GBK、消费者 UTF-8"的假红。
    (standards_dir / "java_coding_standards.json").write_text(
        json.dumps(_java_standards_payload(), ensure_ascii=False), encoding="utf-8"
    )
    (standards_dir / "database_standards.json").write_text(
        json.dumps(_database_standards_payload(), ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture
def standards_data_dir(tmp_path):
    standards_dir = tmp_path / "standards" / "mock"
    standards_dir.mkdir(parents=True)
    _write_mock_standards(standards_dir)

    return standards_dir


@pytest.fixture
def standards_manager(standards_data_dir):
    return StandardsManager(data_dir=standards_data_dir)


@pytest.fixture
def sample_java_standards():
    return {
        "version": "1.0",
        "category": "java_coding",
        "name": "Java编码规范",
        "rules": [
            {
                "id": "JAVA-001",
                "category": "代码规范",
                "subcategory": "异常处理",
                "title": "禁止捕获异常后不做任何处理",
                "content": "捕获异常后必须进行处理",
                "level": "强制",
                "code": "J000001",
                "examples": [],
            }
        ],
    }


@pytest.fixture
def sample_database_standards():
    return {
        "version": "1.0",
        "category": "database_design",
        "name": "数据库设计规范",
        "rules": [
            {
                "id": "DB-001",
                "category": "设计规范",
                "subcategory": "索引设计",
                "title": "禁止使用函数索引",
                "content": "不建议在索引列上使用函数",
                "level": "强制",
                "code": "D000001",
                "examples": [],
            }
        ],
    }
