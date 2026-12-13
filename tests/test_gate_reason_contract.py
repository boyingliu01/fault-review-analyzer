"""Gate 3/4 的 source 契约：钩子读的"为什么"变量必须由门禁脚本自己写出来。

2026-10-20 实测缺陷（xp-gate 0.29.0 + 本仓库）：

钩子 `hooks/pre-commit` 的覆盖率矩阵会把每个门禁的结论解释成"覆盖了 / 没覆盖"：

    _cm_g3=$(classify_coverage_reason "${GATE_3_REASON:-}" "${GATE_3_STATUS:-PASS}")
    _cm_g4=$(classify_coverage_reason "${GATE_4_REASON:-}" "${GATE_4_STATUS:-PASS}")

`GATE_3_REASON` / `GATE_4_REASON` 由**被 source 的门禁脚本**写出来（pre-commit 与
gate-3.sh 在同一个 bash 进程里）。而本仓库的 `githooks/gate-3.sh`（本次修复前）
**从不写 `GATE_3_REASON`** —— 只有全局层 `~/.config/xp-gate/adapters/gate-3.sh` 那份写。
于是：

- 全局层被选中 → 矩阵能区分 `no_source_files_changed` / `tool_not_installed`；
- 仓库层被选中（`githooks/` 命中 `PROJECT_GITHOOKS` 那一档）→ 矩阵一律落成 `unknown`，
  "工具没装所以什么都没查"与"查过且干净"在报告里长得一模一样。

这正是本仓反复遇到的同一类缺陷：**门禁的结论存在，但"结论的理由"丢了**，
报告于是退化成假绿。修复之前先加锁，否则下次有人重写 gate-3.sh 时会再丢一遍。

⚠️ 本测试只锁**仓库自己那份**（`githooks/`）。全局层那份是外部安装产物
（`xp-gate setup-global` 会覆盖它），仓库无法也不该对它做文本锁；两层的口径对齐
由 `scripts/sync_xp_gate.py --check` 负责。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
GITHOOKS: Final = REPO_ROOT / "githooks"

# 钩子里的读取点（覆盖率矩阵）。xp-gate 0.35+ 把它从单体 `pre-commit` 搬进了
# `hooks/gate-entries/gate-13-entry.sh`，所以按"代"收集，不钉单一文件。
_HOOKS_DIR = Path.home() / ".config" / "xp-gate" / "hooks"


def _installed_precommit_sources() -> list[Path]:
    """pre-commit 执行面：单体钩子 + 门禁分片 + lib 库（分片布局）。"""
    sources = [_HOOKS_DIR / "pre-commit"]
    for name in ("gate-entries", "lib"):
        sub = _HOOKS_DIR / name
        if sub.is_dir():
            sources += sorted(sub.glob("*.sh"))
    return [p for p in sources if p.is_file()]


def _assignments(text: str, var: str) -> list[str]:
    """取出所有 `VAR=...` 赋值的右值（忽略注释行）。"""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        m = re.search(rf"(?<![\w]){re.escape(var)}=(.*)$", line)
        if m:
            out.append(m.group(1).strip())
    return out


@pytest.mark.parametrize(
    ("gate_file", "status_var", "reason_var"),
    [
        ("gate-3.sh", "GATE_3_STATUS", "GATE_3_REASON"),
        ("gate-4.sh", "GATE_4_STATUS", "GATE_4_REASON"),
    ],
)
class TestReasonContract:
    def test_gate_writes_the_reason_variable(
        self, gate_file: str, status_var: str, reason_var: str
    ) -> None:
        """仓库层门禁必须自己写 REASON，不能指望钩子替它补。"""
        text = (GITHOOKS / gate_file).read_text(encoding="utf-8")
        reasons = _assignments(text, reason_var)
        assert reasons, (
            f"githooks/{gate_file} 从不写 {reason_var} —— 钩子覆盖率矩阵会把本门禁的结论"
            f"一律解释成 unknown（无法区分『没查』与『查过且干净』）。见本模块 docstring。"
        )
        # 至少要有两个不同取值：只有一处赋值通常意味着"只覆盖了一个分支"。
        non_empty = {r for r in reasons if r and r != '""'}
        assert len(non_empty) >= 2, (
            f"githooks/{gate_file} 的 {reason_var} 只有 {sorted(non_empty)} 一个取值；"
            f"『没有源文件可查』与『工具没装』是两种不同的 skips，必须能区分"
        )

    def test_status_variable_is_still_written(
        self, gate_file: str, status_var: str, reason_var: str
    ) -> None:
        """REASON 不得挤掉 STATUS：两者一起构成 (结论, 理由) 二元组。"""
        text = (GITHOOKS / gate_file).read_text(encoding="utf-8")
        assert _assignments(text, status_var), f"githooks/{gate_file} 未写 {status_var}"


class TestHookStillReadsThem:
    """反向锁：钩子若不再读这两个变量，本仓补 REASON 就变成死代码。"""

    def test_installed_hook_consumes_reason_via_classify(self) -> None:
        sources = _installed_precommit_sources()
        if not sources:
            pytest.skip("本机未安装 xp-gate 全局钩子")
        combined = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sources)
        assert "classify_coverage_reason" in combined, (
            "已安装钩子不再使用 classify_coverage_reason —— 覆盖率矩阵实现变了，"
            "请复核 githooks/gate-3.sh 的 GATE_3_REASON 是否还有读者"
        )
        for var in ("GATE_3_REASON", "GATE_4_REASON"):
            assert re.search(rf"classify_coverage_reason\b[^\n]*\b{var}\b", combined), (
                f"已安装钩子不再把 {var} 交给 classify_coverage_reason 判定；"
                "本仓补的 REASON 已成死代码"
            )
