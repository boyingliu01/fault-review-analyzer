"""简单测试 API 服务器"""

import sys
from pathlib import Path

# 添加上级目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.api.server import create_app

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")


def test_server_init() -> None:
    """冒烟：API 应用能装配。

    原先此处枚举 `app.routes` 与硬编码的 `expected_routes` 比对，两个问题：
    ① 没有任何断言（路由缺失也照样打印 "test passed"），是假检查；
    ② 新版 FastAPI 的 `include_router` 是惰性的，顶层 `app.routes` 只有占位
       `_IncludedRouter`，比对面根本覆盖不到业务路由。
    路由级的真实校验已归 tests/api/test_route_shadowing.py（含惰性 include 展开），
    此处不再保留第二份事实源。
    """
    print("Testing API server initialization...")
    app = create_app(valid_tokens=None)
    print("✓ Server initialized successfully")
    print(f"✓ App title: {app.title}")
    print(f"✓ App version: {app.version}")

    print("\n✅ API server initialization test passed!")
    print("\nTo start the server, run:")
    print("  python -m src.api.server")
    print("\nThen visit:")
    print("  http://localhost:8000/docs")


if __name__ == "__main__":
    test_server_init()
