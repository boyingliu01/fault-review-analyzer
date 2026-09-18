#!/usr/bin/env python3
"""跨平台生成 / 规范化 / 核对 .secrets.baseline（rank 3：密钥控制）。

背景（为什么不能直接 ``detect-secrets scan > .secrets.baseline``）：
    detect-secrets scan 在 Windows 上遍历文件系统时，会把反斜杠路径同时写进
    顶层 ``results`` 键和每条 finding 的嵌套 ``filename`` 字段。但 git 向 pre-commit
    hook 提供的暂存文件名恒为正斜杠（Linux CI 亦然）。detect-secrets 1.5.x 的 hook
    用「嵌套 filename」重建基线查找表 —— 若不规范化，基线内所有已知项都会被当成
    「新密钥」，在每次提交时误阻断（告警疲劳 → 开发者 --no-verify 绕过 → 控制形同虚设）。

本脚本 = detect-secrets scan（排除数据转储 / 二进制 / 缓存目录）+ 路径规范化
（顶层键与嵌套 filename 统一正斜杠、排序、LF 行尾、UTF-8 无 BOM），
一条命令产出可直接提交、跨平台稳定的基线。

用法::

    python scripts/gen_secrets_baseline.py             # 重生成基线
    python scripts/gen_secrets_baseline.py --check     # 只核对，不写文件（CI 用）
    git add .secrets.baseline                          # hook 要求基线已暂存

排除策略：仅扫描源码 / 脚本 / 测试 / 配置 / 文档；数据转储与二进制交给 gitleaks
全历史扫描兜底（见 .gitleaks.toml 与 CI 的 security job）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE = REPO_ROOT / ".secrets.baseline"

# 排除非源码噪声。[/\\] 同时兼容正/反斜杠分隔符，保证双平台一致。
DIR_EXCLUDE = (
    r"(\.venv|\.mypy_cache|\.ruff_cache|\.pytest_cache|__pycache__|\.archlint-cache"
    r"|\.codegraph|\.sprint-state|\.sprint-state-archive|\.speckit|\.claude"
    r"|\.dev-workflow|\.omo|\.qoder|\.worktrees|data|output|htmlcov|node_modules|参考文档)[/\\]"
)
FILE_EXCLUDE = (
    r"(swagger\.json|task_\d+.*data\.json|.*\.xlsx|.*\.pdf|.*\.db|.*\.png|.*\.jpg"
    r"|\.coverage|coverage\.json|\.quality-history\.jsonl|生产环境api\.txt"
    r"|commit-msg\.txt|replacements\.txt|\.secrets\.baseline|EOF)$"
)


def _find_detect_secrets() -> str:
    """定位 detect-secrets 可执行文件；缺失则给出安装指引并退出（fail-closed）。"""
    exe = shutil.which("detect-secrets")
    if not exe:
        sys.exit(
            "❌ 未找到 detect-secrets。请先安装开发依赖："
            'pip install -e ".[dev]"（版本由 pyproject.toml 锁定，需与基线一致）'
        )
    return exe


def _scan(exe: str) -> dict[str, Any]:
    """调用 detect-secrets scan 并返回解析后的基线字典。"""
    cmd = [
        exe,
        "scan",
        "--exclude-files",
        DIR_EXCLUDE,
        "--exclude-files",
        FILE_EXCLUDE,
    ]
    proc = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        sys.exit(f"❌ detect-secrets scan 失败 (exit {proc.returncode}):\n{proc.stderr}")
    result: dict[str, Any] = json.loads(proc.stdout)
    return result


def _normalize(baseline: dict[str, Any]) -> dict[str, Any]:
    """顶层 results 键 + 每条 finding 嵌套 filename 统一为正斜杠，键排序保证稳定。"""
    results: dict[str, list[Any]] = {}
    for key, findings in baseline.get("results", {}).items():
        for item in findings:
            if isinstance(item, dict) and "filename" in item:
                item["filename"] = str(item["filename"]).replace("\\", "/")
        results[key.replace("\\", "/")] = findings
    baseline["results"] = dict(sorted(results.items()))
    return baseline


def _finding_keys(baseline: dict[str, Any]) -> set[tuple[str, str]]:
    """把基线摊平成 `(filename, hashed_secret)` 集合。

    刻意不含 `line_number`：行号会随无关改动漂移，带上它就等于"每次挪行都报新密钥"，
    告警疲劳之后开发者只会 --no-verify 绕过（本脚本要防的正是这件事）。
    """
    return {
        (str(item.get("filename")), str(item.get("hashed_secret")))
        for findings in baseline.get("results", {}).values()
        for item in findings
        if isinstance(item, dict)
    }


def _check(exe: str) -> int:
    """核对已提交基线是否覆盖当前扫描结果；基线外有新 finding 即非零退出（CI 门禁）。"""
    if not BASELINE.exists():
        print(f"❌ {BASELINE} 不存在，请先运行本脚本生成基线", file=sys.stderr)
        return 2
    committed = json.loads(BASELINE.read_text(encoding="utf-8"))
    fresh = _normalize(_scan(exe))
    committed_version = str(committed.get("version", ""))
    fresh_version = str(fresh.get("version", ""))
    if committed_version != fresh_version:
        print(
            f"❌ 版本不一致：基线由 detect-secrets {committed_version} 生成，"
            f"当前环境是 {fresh_version}。插件集与哈希规则随版本变化，"
            '此时比对结果不可信——请安装 pyproject 锁定的版本（pip install -e ".[dev]"）后重试。',
            file=sys.stderr,
        )
        return 2
    known = _finding_keys(committed)
    now = _finding_keys(fresh)
    new = sorted(now - known)
    if new:
        print(f"❌ 基线外新发现 {len(new)} 处疑似密钥：", file=sys.stderr)
        for filename, hashed in new[:20]:
            print(f"   {filename}  {hashed[:12]}", file=sys.stderr)
        print(
            "   处置二选一：真凭据 → 立即轮换并从库里清除（改历史）；\n"
            "   误报 → 就地加 `# pragma: allowlist secret`，或确认无误后重跑\n"
            "   `python scripts/gen_secrets_baseline.py && git add .secrets.baseline` 收进基线。",
            file=sys.stderr,
        )
        return 1
    gone = sorted(known - now)
    print(
        f"✅ 基线核对通过：当前扫描 {len(now)} 处 finding 全部在 .secrets.baseline 内"
        + (f"（另有 {len(gone)} 条已随代码消失，可择机重生成收敛，非失败）" if gone else "")
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 / 核对 .secrets.baseline")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只与已提交基线比对（出现基线外新密钥则退出码 1），不写文件",
    )
    args = parser.parse_args(argv)

    exe = _find_detect_secrets()
    if args.check:
        return _check(exe)

    baseline = _normalize(_scan(exe))

    out = json.dumps(baseline, indent=2, ensure_ascii=False) + "\n"
    # newline="\n" 强制 LF；utf-8 无 BOM。与 .gitattributes(.secrets.baseline eol=lf) 一致。
    BASELINE.write_text(out, encoding="utf-8", newline="\n")

    raw = BASELINE.read_bytes()
    findings = sum(len(v) for v in baseline["results"].values())
    has_crlf = b"\r\n" in raw
    key_backslash = any("\\" in k for k in baseline["results"])
    nested_backslash = any(
        "\\" in str(item.get("filename", ""))
        for lst in baseline["results"].values()
        for item in lst
        if isinstance(item, dict)
    )
    print(
        f"✅ 已写入 {BASELINE.name}: {len(raw)} bytes, "
        f"{findings} findings / {len(baseline['results'])} files"
    )
    print(
        f"   自检: has_crlf={has_crlf} key_backslash={key_backslash} "
        f"nested_filename_backslash={nested_backslash}"
    )
    if has_crlf or key_backslash or nested_backslash:
        sys.exit("❌ 规范化未通过，请勿提交该基线。")
    print("   下一步：git add .secrets.baseline（detect-secrets-hook 要求基线已暂存）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
