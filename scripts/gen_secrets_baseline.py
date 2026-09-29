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
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE = REPO_ROOT / ".secrets.baseline"

# 排除非源码噪声。[/\\] 同时兼容正/反斜杠分隔符，保证双平台一致。
# `.git` 只在 --all-files 路径下才可能被走到（见 _git_lists_tracked_files），那里没有
# git 的枚举面兜底，得靠这条挡住内库对象与 `.git/config`（可能写着远端凭据）。
DIR_EXCLUDE = (
    r"(\.git|\.venv|\.mypy_cache|\.ruff_cache|\.pytest_cache|__pycache__|\.archlint-cache"
    r"|\.codegraph|\.sprint-state|\.sprint-state-archive|\.speckit|\.claude"
    r"|\.dev-workflow|\.omo|\.qoder|\.worktrees|data|output|htmlcov|node_modules|参考文档)[/\\]"
)
FILE_EXCLUDE = (
    r"(swagger\.json|task_\d+.*data\.json|.*\.xlsx|.*\.pdf|.*\.db|.*\.png|.*\.jpg"
    r"|\.coverage|coverage\.json|\.quality-history\.jsonl|生产环境api\.txt"
    r"|commit-msg\.txt|replacements\.txt|\.secrets\.baseline|EOF)$"
)


def _find_detect_secrets() -> str:
    """定位 detect-secrets 可执行文件；缺失则给出安装指引并退出（fail-closed）。

    查找顺序：**当前解释器同目录**（venv 的 Scripts）优先于 PATH。pyproject 把版本锁在
    项目 venv 里，而 PATH 上可能另有全局安装（本机实测 1.5.47 与锁定的 1.5.0 不一致，
    插件集与关键字规则都不同），优先用"正在跑这个脚本的解释器"自带的工具，
    比对/生成结果才与仓库锁定版本同源。
    """
    cand = Path(sys.executable).with_name(
        "detect-secrets.exe" if os.name == "nt" else "detect-secrets"
    )
    if cand.exists():
        return str(cand)
    exe = shutil.which("detect-secrets")
    if not exe:
        sys.exit(
            "❌ 未找到 detect-secrets。请先安装开发依赖："
            'pip install -e ".[dev]"（版本由 pyproject.toml 锁定，需与基线一致）'
        )
    return exe


def _git_lists_tracked_files(root: Path) -> bool:
    """root 下是否存在 git 能枚举到的已跟踪文件（= detect-secrets 默认枚举面是否可用）。

    detect-secrets 不带 `--all-files` 时用 `git ls-files` 枚举：在**非 git 目录**里它
    只往 stderr 警告一句 "Did not detect git repository"，
    然后**静默产出空 results 并 exit 0**。2026-09-29 实测（#41）：构建器重生成与 A6 都在
    临时目录里跑，于是交付基线会退化成空基线、`--check` 退化成"永远绿的空比对"——
    正是本套门禁要防的摆设形态。实测三场景：仓库根 566 个跟踪文件 → 走默认；
    `output/_tprime_staging`（在库内但整树未跟踪）与系统临时目录 → 均为 0，须走
    `--all-files`（后者还能顺带修掉"按相对路径名撞上跟踪文件才被扫到"的漏扫）。
    """
    proc = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        ["git", "-C", str(root), "ls-files"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _scan_env() -> dict[str, str]:
    """给 detect-secrets 的子进程注入 `core.quotepath=false`。

    detect-secrets 经 `git ls-files` 拿文件清单，而 git 默认把非 ASCII 路径转义成
    `"docs/\\347\\240\\224..."`（带引号 + 八进制），与遍历时的真实路径对不上 →
    **名字含中文的文件永远进不了扫描面**。2026-09-29 实测：仓库里 4 个中文名文件
    （`docs/研发云集成改造方案.md` 的 `api_key` 合成占位、`docs/规范库内容.txt`
    的 Java 样例、竞赛材料与 skill 手册各一）在整库扫描中静默漏检，单文件扫描却能抓到；
    基线 39 个键里零非 ASCII 即是旁证。用 git 的 GIT_CONFIG_* 环境注入（git ≥ 2.31）
    修正，无需改 detect-secrets 的调用方式。
    """
    env = {**os.environ}
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "core.quotepath"
    env["GIT_CONFIG_VALUE_0"] = "false"
    return env


def scan_tree(root: Path, exe: str) -> dict[str, Any]:
    """对任意目录跑同一套扫描 + 规范化，返回基线字典。

    `_scan`（主线仓库）与 build_delivery_tree 的交付基线重生成共用这里，
    保证排除面与规范化只有一份实现。失败即 SystemExit（调用方可捕获）。
    """
    cmd = [exe, "scan"]
    if not _git_lists_tracked_files(root):
        cmd.append("--all-files")
    cmd += [
        "--exclude-files",
        DIR_EXCLUDE,
        "--exclude-files",
        FILE_EXCLUDE,
    ]
    proc = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        cmd,
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        env=_scan_env(),
    )
    if proc.returncode != 0:
        sys.exit(f"❌ detect-secrets scan 失败 (exit {proc.returncode}):\n{proc.stderr}")
    result: dict[str, Any] = json.loads(proc.stdout)
    return _normalize(result)


def _scan(exe: str) -> dict[str, Any]:
    """调用 detect-secrets scan 并返回解析后的基线字典。"""
    return scan_tree(REPO_ROOT, exe)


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
