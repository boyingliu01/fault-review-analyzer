#!/usr/bin/env python3
"""严格代码检查脚本 - 运行所有静态检查工具"""

import subprocess
import sys
from pathlib import Path

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")


def run_command(cmd: list[str], description: str) -> tuple[int, str, str]:
    """运行命令并返回结果"""
    print(f"\n{'=' * 60}")
    print(f"🔍 {description}")
    print(f"{'=' * 60}")
    print(f"命令: {' '.join(cmd)}")
    print()

    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

    if result.stdout:
        print("STDOUT:")
        print(result.stdout)

    if result.stderr:
        print("STDERR:")
        print(result.stderr)

    print(f"\n返回码: {result.returncode}")
    return result.returncode, result.stdout, result.stderr


# 严格检查用的 Ruff 排除规则（原样保留，勿"顺手清理"）
_RUFF_STRICT_IGNORE = (
    "D,E501,W503,ANN101,ANN102,ANN401,FBT001,FBT002,TRY003,EM101,EM102,"
    "RET504,RET505,PLR0911,PLR0912,PLR0913,PLR0915,C901,PGH003,S101,S311,"
    "S105,S106,S108,S110,S607,S602,S603,S310"
)

# (描述, 命令) —— 顺序即执行顺序与汇总顺序
CHECKS: list[tuple[str, list[str]]] = [
    ("Ruff 格式检查", ["python", "-m", "ruff", "format", "--check", "src/", "tests/"]),
    ("Ruff 代码检查", ["python", "-m", "ruff", "check", "src/", "tests/"]),
    (
        "Ruff 严格检查 (全部规则)",
        [
            "python",
            "-m",
            "ruff",
            "check",
            "--select",
            "ALL",
            "--ignore",
            _RUFF_STRICT_IGNORE,
            "src/",
            "tests/",
        ],
    ),
    ("MyPy 类型检查", ["python", "-m", "mypy", "src/", "--ignore-missing-imports"]),
    (
        "运行测试套件",
        [
            "python",
            "-m",
            "pytest",
            "tests/",
            "--ignore=tests/e2e",
            "--ignore=tests/rules/test_engine.py",
            "--ignore=tests/cache/test_manager_task22.py",
            "-q",
            "--tb=short",
        ],
    ),
]


def _run_all_checks() -> list[int]:
    """按表逐项执行，返回各项返回码（顺序与 CHECKS 一致）。"""
    return [run_command(cmd, desc)[0] for desc, cmd in CHECKS]


def _print_summary(results: list[int]) -> int:
    """打汇总并返回进程退出码。"""
    print(f"\n{'=' * 60}")
    print("📊 检查结果汇总")
    print(f"{'=' * 60}")

    passed = sum(not r for r in results)
    failed = len(results) - passed

    print(f"✅ 通过: {passed}")
    print(f"❌ 失败: {failed}")

    if failed == 0:
        print("\n🎉 所有检查通过！代码质量优秀！")
        return 0
    print("\n⚠️ 部分检查未通过，请查看详细输出。")
    return 1


def main() -> int:
    """主函数"""
    project_root = Path(__file__).parent.parent
    sys.path.insert(0, str(project_root))

    print("🚀 启动严格代码检查")
    print(f"项目目录: {project_root}")

    return _print_summary(_run_all_checks())


if __name__ == "__main__":
    sys.exit(main())
