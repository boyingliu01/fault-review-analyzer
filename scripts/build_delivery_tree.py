"""M1.1 脱敏交付树构建：master 现树 + 入库显式策略 → 交付树 T'。

设计约束（docs/研发云集成改造方案.md §3-M1.1/M1.2）：
- 清单驱动而非两树 diff：排除/改名/改写/覆盖全部来自 scripts/delivery_policy.py；
- fail-closed：交付内容中出现未知真实单号、或残扫命中白名单外的敏感形态，构建立即失败；
- 幂等：同源树重跑两次产出同一 tree hash（经临时 index 的 git write-tree，无时间戳）；
- oracle（a0aedc7）只作验证参照，不是构建输入（OVERRIDE_FILES 例外，见策略文件说明）；
- `.secrets.baseline` 由本构建器在 T' 内容上**重生成**（不是任何现成副本）——交付侧 token
  改写会改变 finding 哈希，沿用主线/pre-share 副本会让交付仓 CI 的 security job 开盒即红；
  依赖 detect-secrets（pyproject 锁定版本，缺失或版本不符即 fail-closed）；扫描经
  `gen_secrets_baseline.scan_tree` 而非裸 `scan`（扫描面是临时目录、非 git 仓库，必须由它
  自动补 `--all-files`，否则 detect-secrets 静默扫 0 个文件 → 产出空基线）。

用法：
    python scripts/build_delivery_tree.py                  # 构建 + 自检 + 报告
    python scripts/build_delivery_tree.py --verify         # 附加：与 a0aedc7 逐 blob 对比
    python scripts/build_delivery_tree.py --out DIR        # 同时落盘 staging 目录
退出码：0 = 全部自检通过；2 = 存在违例（详情见报告与 stderr）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal, overload

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import delivery_policy as P  # noqa: E402
from scripts import gen_secrets_baseline as GS  # noqa: E402

ORACLE_REF = "internal-open-source"

#: 缺少验收 ref 时的退出码（与"断言失败"区分，issue #93：两者外观一致会误导归因）。
MISSING_REF_EXIT_CODE = 3

# oracle 的**钉住版**（2026-10-26 引入，专供携带面使用）。
#
# 为什么携带面需要它：
#   `internal-open-source` 是**会随发布移动的分支**（runbook 第 2 步 `git branch -f`）。
#   携带面要回答的是"上一次真实**发布出去**的交付树里有什么"，这必须是**已发布**的快照，
#   而不是"我本地刚 build 出来还没推的东西"。用可移动分支会让携带源变成自己的产物。
#
# ⚠️ 但 ledger 前提校验（MAINLINE_DELETED / ORACLE_ONLY_ALLOWED 的"条目必须真的在
#    oracle 树里"）**不能**用它 —— 那三个面的语义是"**当前 oracle** 树"，即 ORACLE_REF。
#   实测反例：`.dev-workflow/config.yml` 在 ORACLE_REF(dd9e06c) 里存在、在已发布快照
#   c134fa6 里不存在（远端交付树从未带过它）。把 ledger 挂到钉住快照上会误判这条为
#   "陈旧应销账" —— 我 2026-10-26 正是这样误销了一次，后来按 ORACLE_REF 实测才纠正。
#   ⇒ ledger 用什么 ref，取决于该面自己的语义，不能图省事统一。
#
# 待办：每次发布后把本常量推进到新交付树，并同步 CARRIED_REF。
ORACLE_PINNED_REF = "delivery-oracle-v0.10.13"

# 交付树条目：(mode, content, action, counts)。content 恒为 str——文本内容或
# blob sha（action ∈ _SHA_ACTIONS 时），由 action 区分语义。
BuildEntry = tuple[str, str, str, "dict[str, int] | None"]

# 语义前提是"条目在**当前** oracle 树里"的三个面（判据来自 2026-10-06 走查批 E 的 F1）。
# A2/A1 早已双向核对这些面，但只在跑到 verify_delivery.py 时才报，且报的是"陈旧记账"
# 这类结果性描述——看不出根因往往是 **oracle 指针被移动/重建**（本仓实测：`internal-open-source`
# 的 reflog 有四次 Reset，#34 那批路径按旧 oracle 登记，新 oracle 从未含它们，于是 22 条
# 账静默腐烂，直到下次分发前核对才红）。构建阶段先按名字点破前提，改账的人不必自己反推。
_LEDGER_FACES_REQUIRING_ORACLE: tuple[tuple[str, str], ...] = (
    ("MAINLINE_DELETED", "oracle 有、主线已无"),
    ("ORACLE_ONLY_ALLOWED", "oracle 有、T' 未带"),
    ("INTENTIONAL_DIFF", "两侧都在、内容不同"),
)


def ledger_violations_against_oracle(oracle_paths: set[str]) -> list[str]:
    """台账条目必须真的在当前 oracle 树里；返回违例描述（空 = 相符）。"""
    problems: list[str] = []
    for face_name, meaning in _LEDGER_FACES_REQUIRING_ORACLE:
        entries = frozenset(getattr(P, face_name))
        absent = sorted(entries - oracle_paths)
        if absent:
            problems.append(
                f"{face_name} 的 {len(absent)}/{len(entries)} 条不在当前 oracle（{ORACLE_REF}）树里——"
                f"该面的语义「{meaning}」前提不成立（oracle 被移动/重建过？两侧都无不构成比对面，"
                f"应销账或改登正确面）：{absent}"
            )
    return problems


@overload
def git(*args: str) -> str: ...


@overload
def git(*args: str, binary: Literal[True]) -> bytes: ...


def git(*args: str, binary: bool = False) -> str | bytes:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        capture_output=True,
        check=True,
    )
    return proc.stdout if binary else proc.stdout.decode("utf-8", errors="replace")


def ls_tree(ref: str) -> dict[str, tuple[str, str]]:
    """ref → {path: (mode, blob_sha)}，不含子模块/ symlink 之外的特判（本仓库无）。

    ref 不可解析（对象已 GC / 从未推送）时给一句明确结论与专属退出码，
    而不是让 `git ls-tree` 的 CalledProcessError traceback 冒到最外层——
    那种形态与"改动导致构建失败"外观一致，会把环境缺口算到最近一次改动上（#93）。
    """
    try:
        out = git("ls-tree", "-r", ref)
    except subprocess.CalledProcessError:
        print(
            f"缺少验收 ref（git 无法解析）：{ref} —— 构建与 A1–A6 断言均未执行；"
            "对象可能已随分支删除被 GC，需从仍持有该 ref 的机器补推（issue #93）",
            file=sys.stderr,
        )
        raise SystemExit(MISSING_REF_EXIT_CODE) from None
    entries: dict[str, tuple[str, str]] = {}
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        mode, _, sha = meta.split()
        entries[path] = (mode, sha)
    return entries


def blob(ref: str, sha: str) -> bytes:
    return subprocess.run(
        ["git", "cat-file", "blob", sha], capture_output=True, check=True
    ).stdout  # sha 已由 ls-tree 给出，非用户输入


def _is_suffix_pattern(pat: str) -> bool:
    return pat.startswith("*") and "*" not in pat[1:]


def _is_prefix_pattern(pat: str) -> bool:
    return pat.endswith("*") and "*" not in pat[:-1]


def _matches_pattern(path: str, pat: str) -> bool:
    """单个通配模式是否命中路径。

    四种形态，语义必须与旧实现逐字一致（避免"清单自一致"检查验证一个不同规则）：
    ``*suffix`` / ``prefix*`` / ``prefix*suffix``（含内部 `*`）/ 无 `*` 的精确串。
    注意判定顺序：`*suffix` 优先于 `prefix*`，与旧实现的 if/elif 链一致。
    """
    if _is_suffix_pattern(pat):
        return path.endswith(pat[1:])
    if _is_prefix_pattern(pat):
        return path.startswith(pat[:-1])
    if "*" in pat:
        prefix, _, suffix = pat.partition("*")
        return path.startswith(prefix) and path.endswith(suffix)
    return path == pat


def _in_excluded_dir(path: str) -> bool:
    return any(path == d or path.startswith(d + "/") for d in P.EXCLUDE_DIRS)


def is_excluded(path: str) -> bool:
    """路径是否落在交付排除面。

    语义（目录前缀 / 通配 / 例外放行）以本函数为唯一事实源：构建主循环与
    tests/scripts/test_delivery_policy_consistency.py 都调它，测试不得另写一份
    ——排除语义一旦有两份，清单自一致性检查就会验证一个构建根本不用的规则。
    """
    if path in P.EXCLUDE_FILE_EXCEPTIONS:
        return False
    if path in P.EXCLUDE_FILES:
        return True
    if any(_matches_pattern(path, pat) for pat in P.EXCLUDE_PATTERNS):
        return True
    return _in_excluded_dir(path)


def _renamed(path: str) -> str | None:
    """目录改名规则（delivery_policy.RENAME_DIRS）命中的输出路径；未命中为 None。"""
    for src, dst in P.RENAME_DIRS:
        if path.startswith(src):
            return dst + path[len(src) :]
    return None


def _fix_mode(path: str, mode: str) -> str:
    """脚本目录下的 .sh 要给执行位，其余模式原样。"""
    if path.startswith(P.EXEC_BIT_DIRS) and path.endswith(".sh"):
        return "100755"
    return mode


def _run_in_index(env: dict[str, str], *a: str) -> None:
    """在临时 index 上跑一条 git 子命令（write_tree 的落库通道）。"""
    subprocess.run(["git", *a], env=env, capture_output=True, check=True)


class ContentRewriter:
    """交付树的**内容改写面**：token 替换、文件级特例、规范库裁剪、残扫。

    与 `DeliveryBuilder` 的分工：那边管"遍历哪些条目、产出哪棵树"，这边管
    "一个条目的字节怎么变、越界怎么判"。预编译的 token / 残扫正则与 report
    回写通道都由构造时传入——错误仍汇进构建器同一份 `report["errors"]`。
    """

    def __init__(self, source_ref: str, report: dict[str, Any]) -> None:
        self.source_ref = source_ref
        self.report = report
        # token 引擎预编译
        self._delete = list(P.DELETE_EXACT)
        self._replace = sorted(P.REPLACE_EXACT.items(), key=lambda kv: -len(kv[0]))
        ticket_re = "|".join(sorted(P.TICKET_MAP, key=len, reverse=True))
        self._ticket_rx = re.compile(rf"(?<![0-9])(?:{ticket_re})(?![0-9])")
        self._residual_rx = [(name, re.compile(rx)) for name, rx in P.RESIDUAL_PATTERNS]

    def _fail(self, msg: str) -> None:
        self.report["errors"].append(msg)

    def _apply_tokens(self, text: str, _path: str) -> tuple[str, dict[str, int]]:
        counts: dict[str, int] = {}
        for pat in self._delete:
            n = text.count(pat)
            if n:
                text = text.replace(pat, "")
                counts[f"删除:{pat[:24]}…"] = n
        for old, new in self._replace:
            n = text.count(old)
            if n:
                text = text.replace(old, new)
                counts[f"{old}→{new}"] = n

        def sub_ticket(m: re.Match[str]) -> str:
            counts[f"票号{m.group(0)}"] = counts.get(f"票号{m.group(0)}", 0) + 1
            return P.TICKET_MAP[m.group(0)]

        text = self._ticket_rx.sub(sub_ticket, text)
        return text, counts

    def _apply_file_replace(self, text: str, path: str) -> tuple[str, dict[str, int]]:
        """文件级特例替换（delivery_policy.FILE_REPLACE，先于全局 token）。

        命中数 0 不报错——特例只在对应文件演进时才可能落空，残扫与 parity 会兜底。
        """
        counts: dict[str, int] = {}
        for old, new in P.FILE_REPLACE.get(path, {}).items():
            n = text.count(old)
            if n:
                text = text.replace(old, new)
                counts[f"[{path}] {old[:20]}…"] = n
        return text, counts

    def _allowlist_for(self, path: str, name: str) -> frozenset[str]:
        """该路径/规则名对应的放行值集合（无命中则空集）。"""
        allow: frozenset[str] = frozenset()
        for apath, aname, avals in P.RESIDUAL_ALLOWLIST:
            if apath == path and aname == name:
                allow = avals
        return allow

    def _one_residual(self, text: str, path: str, name: str, rx: re.Pattern[str]) -> str | None:
        """单个残留规则的命中描述；无越界命中返回 None。"""
        hits = {m.group(0) for m in rx.finditer(text)}
        bad = sorted(hits - self._allowlist_for(path, name))
        if not bad:
            return None
        ellipsis = "…" if len(bad) > 8 else ""
        return f"{path}: [{name}] 命中 {bad[:8]}{ellipsis}"

    def scan_residual(self, text: str, path: str) -> list[str]:
        found = (self._one_residual(text, path, name, rx) for name, rx in self._residual_rx)
        return [problem for problem in found if problem is not None]

    def _pinned_blob_ok(self, path: str, sha: str) -> bool:
        """规范库 blob 必须等于钉住的那份；否则 fail 并返回 False。"""
        trim = P.SPEC_LIBRARY_TRIM
        if sha == trim["pinned_blob"]:
            return True
        self._fail(
            f"{path} 内容已演进（{sha[:7]} ≠ 钉住 {trim['pinned_blob'][:7]}），"
            "裁剪行段失效——需重新推导 keep_ranges（见 delivery_policy.SPEC_LIBRARY_TRIM）"
        )
        return False

    def _cut_ranges(self, text: str) -> str:
        """按 keep_ranges 裁行段，并在需要时插入 prelude。"""
        trim = P.SPEC_LIBRARY_TRIM
        lines = text.splitlines(keepends=True)
        kept = "".join("".join(lines[s - 1 : e]) for s, e in trim["keep_ranges"] if e <= len(lines))
        prelude = trim.get("insert_prelude")
        return "\n".join(prelude) + "\n" + kept if prelude else kept

    def _trim_spec_library(self, path: str, sha: str, text: str) -> str | None:
        """规范库裁剪；blob 已演进导致裁剪行段失效时返回 None（并已 _fail）。"""
        if path != P.SPEC_LIBRARY_TRIM["path"]:
            return text
        if not self._pinned_blob_ok(path, sha):
            return None
        return self._cut_ranges(text)

    def _rewrite_text(self, path: str, out_path: str, trimmed: str) -> tuple[str, dict[str, int]]:
        """文本改写 + 残扫；返回 (新文本, 替换计数)。"""
        new_text, counts = self._apply_file_replace(trimmed, path)
        new_text, more = self._apply_tokens(new_text, path)
        counts.update(more)
        for problem in self.scan_residual(new_text, out_path):
            self._fail(f"残扫命中：{problem}")
        return new_text, counts

    def rewrite_entry(self, path: str, out_path: str, mode: str, sha: str) -> BuildEntry | None:
        """普通文件的改写路径（二进制透传 / 文本改写 + 残扫）。"""
        raw = blob(self.source_ref, sha)
        if b"\0" in raw:
            return (mode, sha, "binary-verbatim", None)
        trimmed = self._trim_spec_library(path, sha, raw.decode("utf-8", errors="surrogateescape"))
        if trimmed is None:
            return None
        new_text, counts = self._rewrite_text(path, out_path, trimmed)
        action = "token-rewrite" if counts else "verbatim"
        return (mode, new_text, action, counts or None)


class DeliveryBuilder:
    """交付树 T' 的构建器：清单驱动，而不是两树 diff。

    四个数据面在 `__init__` 里各自解析一次：`src`（源树）、`override_src`
    （显式覆盖面 OVERRIDE_REF）、`carried_src`（只从已发布交付仓携带的面）、
    `oracle`（仅作 `verify` 的对照参照，从不作为构建输入）。

    语义要点：

    - **fail-closed**：未知真实单号、残扫越界、override 源缺失 / 无操作、携带面
      缺文件……任一命中都记进 `report["errors"]`，`main` 据此 exit 2；
    - **幂等**：同源树重跑产出同一 tree hash（经临时 index 的 `git write-tree`）；
    - **改写面在 `ContentRewriter`**：token 替换、文件级特例、规范库裁剪与残扫
      都不碰本类状态，本类只回答"遍历哪些条目、产出哪棵树"。
    """

    def __init__(self, source_ref: str) -> None:
        self.source_ref = source_ref
        self.src = ls_tree(source_ref)
        # 三个 ref 都经回落链解析（#93 路线 2）：首选不可解析时用上一次已发布的交付仓，
        # 并在 stderr 说明用的是哪棵树。原 ref 一旦恢复，仍优先命中它。
        self.override_src = ls_tree(P.resolve_delivery_ref("OVERRIDE_REF", P.OVERRIDE_REF))
        self.oracle = ls_tree(P.resolve_delivery_ref("ORACLE_REF", ORACLE_REF))
        # 携带面：只从 CARRIED_REF 取，从不看主线（语义见 delivery_policy 的说明）。
        self.carried_src = ls_tree(P.resolve_delivery_ref("CARRIED_REF", P.CARRIED_REF))
        self.report: dict[str, Any] = {"source": source_ref, "actions": {}, "errors": []}
        # 改写面整体交给协作者：token 引擎与残扫正则在那里预编译，
        # report 仍用构建器这一份（错误、动作都汇到同一份报告）。
        self._rewriter = ContentRewriter(source_ref, self.report)

    def _fail(self, msg: str) -> None:
        self.report["errors"].append(msg)

    # -- 主流程 ---------------------------------------------------------------
    def _override_entry(self, path: str, sha: str) -> tuple[BuildEntry | None, str | None]:
        """处理 OVERRIDE_FILES 里的一条；返回 (条目, 失败原因)。

        两条 fail-closed 都在这里：override 源缺失、override 无操作。
        """
        if path not in self.override_src:
            return None, f"override 源缺失：{path} 在 {P.OVERRIDE_REF} 中不存在"
        if self.override_src[path][1] == sha:
            # no-op 覆盖今天不改变任何字节，因此不会报错；但它会在源树此后演进时
            # 把交付物静默冻结在 pre-share 旧版（那条分支不会跟着主线走）。
            # 已实测三个此类条目（ci.yml / .gitleaks.toml / gate-8.sh），故 fail-closed。
            return None, (
                f"override 无操作：{path} 在 {P.OVERRIDE_REF} 与源树内容相同——"
                "保留它会在源树演进后静默把交付物冻结在旧版，请从 OVERRIDE_FILES 删除"
            )
        return (self.override_src[path][0], self.override_src[path][1], "override", None), None

    def _record_rename(self, path: str) -> str:
        """算出输出路径并记录重命名动作；返回 out_path。"""
        out_path = _renamed(path) or path
        if out_path != path:
            self.report["actions"][path] = f"rename→{out_path}"
        return out_path

    def _apply_override(
        self, result: dict[str, BuildEntry], out_path: str, path: str, sha: str
    ) -> None:
        """处理一条 override 条目（失败已记录，不写 result）。"""
        entry, reason = self._override_entry(path, sha)
        if reason is not None:
            self._fail(reason)
            return
        if entry is not None:
            result[out_path] = entry

    def _one_file(self, result: dict[str, BuildEntry], path: str, mode: str, sha: str) -> None:
        """构建主循环的单文件处理。"""
        if is_excluded(path):
            self.report["actions"][path] = "exclude"
            return
        out_path = self._record_rename(path)
        if path in P.OVERRIDE_FILES:
            self._apply_override(result, out_path, path, sha)
            return
        built = self._rewriter.rewrite_entry(path, out_path, mode, sha)
        if built is not None:
            result[out_path] = built

    def _backfill_overrides(self, result: dict[str, BuildEntry]) -> None:
        """override 补漏：交付专属文件（如 githooks/pre-commit）不在 master 树上，
        主循环遍历 self.src 不会命中，这里按 policy 补齐。
        """
        for path in sorted(P.OVERRIDE_FILES - set(self.src)):
            if path not in self.override_src:
                self._fail(f"override 源缺失：{path} 在 {P.OVERRIDE_REF} 中不存在")
                continue
            result[path] = (
                self.override_src[path][0],
                self.override_src[path][1],
                "override",
                None,
            )
            self.report["actions"][path] = f"override（master 树无此文件，取自 {P.OVERRIDE_REF}）"

    def _carry_remote(self, result: dict[str, BuildEntry]) -> None:
        """把 CARRIED_FROM_REMOTE 里的文件从 CARRIED_REF 原样带进交付树。

        与 override 的关键区别：**从不看主线**。这些文件只存在于已发布的交付仓，
        主线里要么没有、要么是未脱敏的另一份（参赛材料就是后者）。
        缺一个即 fail-closed —— 携带面语义是"不许丢"，不是"有则带上"。
        """
        for path in sorted(P.CARRIED_FROM_REMOTE):
            entry = self.carried_src.get(path)
            if entry is None:
                self._fail(f"携带源缺失：{path} 在 {P.CARRIED_REF} 中不存在")
                continue
            self._scan_carried(entry[1], path)
            result[path] = (entry[0], entry[1], "carried", None)
            self.report["actions"][path] = f"carried（原样携带自 {P.CARRIED_REF}）"

    def _scan_carried(self, sha: str, path: str) -> None:
        """对携带文件按其**真实内容**做残扫与单号扫描。

        携带条目的 content 字段是 blob sha（不是文本），scan_unknown_tickets 与
        _rewrite_entry 都会跳过它。但"跳过"等于放过——本批 8 份参赛材料实测就有
        28 处敏感词命中（研发云 / iwhalecloud / Singtel），全部靠 RESIDUAL_ALLOWLIST
        逐条显式豁免才允许进包。所以这里必须真的读内容扫一遍：
        **豁免的前提是扫过并且逐条登记，不是不扫**。
        """
        text = blob(P.CARRIED_REF, sha).decode("utf-8", errors="surrogateescape")
        for problem in self._rewriter.scan_residual(text, path):
            self._fail(f"携带文件残扫越界：{problem}")
        unknown_rx = re.compile(r"(?<![0-9])(11[0-9]{6})(?![0-9])")
        known = set(P.TICKET_MAP) | P.SYNTHETIC_TICKETS
        for m in unknown_rx.finditer(text):
            if m.group(1) not in known:
                self._fail(f"携带文件含未知真实单号 {m.group(1)}（{path}）")

    def build(self) -> dict[str, BuildEntry]:
        result: dict[str, BuildEntry] = {}
        for path, (mode, sha) in sorted(self.src.items()):
            self._one_file(result, path, mode, sha)
        self._backfill_overrides(result)
        self._carry_remote(result)
        return result

    def scan_unknown_tickets(self, built: dict[str, BuildEntry]) -> None:
        known = set(P.TICKET_MAP) | P.SYNTHETIC_TICKETS
        unknown_rx = re.compile(r"(?<![0-9])(11[0-9]{6})(?![0-9])")
        for path, entry in sorted(built.items()):
            if entry[2] in self._SHA_ACTIONS:
                continue  # content 是 blob sha，40 位十六进制可能撞出假票号
            for m in unknown_rx.finditer(entry[1]):
                if m.group(1) not in known:
                    self._fail(
                        f"未知真实单号 {m.group(1)}（{path}）——请补充 TICKET_MAP 或确认合成号"
                    )

    # -- 产物 -----------------------------------------------------------------
    _SHA_ACTIONS = (
        "override",
        "binary-verbatim",
        "carried",
    )  # 这些 action 的 content 字段已是 blob sha

    def _resolve_sha(self, entry: BuildEntry, path: str = "") -> str:
        _mode, content, action, _counts = entry
        if action in self._SHA_ACTIONS:
            return content
        proc = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            input=content.encode("utf-8", errors="surrogateescape"),
            capture_output=True,
        )
        if proc.returncode != 0:
            raise SystemExit(
                f"hash-object 失败（exit {proc.returncode}）path={path} "
                f"bytes={len(content)} stderr={proc.stderr.decode('utf-8', errors='replace')}"
            )
        return proc.stdout.decode().strip()

    def write_tree(self, built: dict[str, BuildEntry]) -> str:
        with tempfile.TemporaryDirectory() as td:
            idx = str(Path(td) / "index")
            env = {**os.environ, "GIT_INDEX_FILE": idx}

            _run_in_index(env, "read-tree", "--empty")
            for path, entry in sorted(built.items()):
                sha = self._resolve_sha(entry, path)
                mode = _fix_mode(path, entry[0])
                _run_in_index(env, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}")
            tree = (
                subprocess.run(["git", "write-tree"], env=env, capture_output=True, check=True)
                .stdout.decode()
                .strip()
            )
        return tree

    def emit_dir(self, built: dict[str, BuildEntry], out: Path) -> None:
        self._write_files(built, out)

    def _write_files(self, built: dict[str, BuildEntry], out: Path) -> None:
        for path, entry in built.items():
            fp = out / path
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(
                subprocess.run(
                    ["git", "cat-file", "blob", self._resolve_sha(entry)],
                    capture_output=True,
                    check=True,
                ).stdout
            )
            if _fix_mode(path, entry[0]) == "100755":
                fp.chmod(0o755)

    # -- 交付树自洽：密钥基线重生成 ---------------------------------------------
    def _baseline_precheck(self, built: dict[str, BuildEntry], rel: str) -> bool:
        """缺文件 / 列入 OVERRIDE_FILES 两个 fail-closed；通过返回 True。"""
        if rel not in built:
            self._fail(
                f"T' 缺 {rel}：交付仓 security job 的 `--check` 会以 exit 2 判红。"
                "它必须由本构建器在 T' 内容上重生成，不得排除。"
            )
            return False
        if rel in P.OVERRIDE_FILES:
            self._fail(
                f"{rel} 不得列入 OVERRIDE_FILES：取现成副本与本重生成机制互相矛盾，"
                "且交付侧改写会使副本哈希失效"
            )
            return False
        return True

    def _rescan_baseline(self, built: dict[str, BuildEntry], rel: str) -> dict[str, Any] | None:
        """在 T' 内容上重跑扫描；工具跑不起来则 fail 并返回 None。"""
        try:
            exe = GS._find_detect_secrets()
            with tempfile.TemporaryDirectory(prefix="tprime-secrets-scan-") as td:
                self._write_files(built, Path(td))
                return dict(GS.scan_tree(Path(td), exe))
        except SystemExit as e:  # scan_tree / _find_detect_secrets 的 fail-closed 出口
            self._fail(f"{rel} 重生成失败：{e}")
            return None

    def _check_version(self, fresh: dict[str, Any], pinned: str) -> bool:
        """本机工具版本必须等于仓库锁定版本，否则 CI 会判 exit 2。"""
        fresh_version = str(fresh.get("version", ""))
        if fresh_version == pinned:
            return True
        self._fail(
            f"detect-secrets 版本不一致：本机 {fresh_version} ≠ 仓库锁定 {pinned}。"
            '请用项目 venv 重建（pip install -e ".[dev]"），否则交付基线会被 CI 判 exit 2'
        )
        return False

    def regen_secrets_baseline(self, built: dict[str, BuildEntry]) -> None:
        """用 T' 自身内容重生成 `.secrets.baseline`（2026-09-29 #41 实测后落地）。

        为什么必须重生成：交付侧 token 改写会改变 finding 的哈希——同一条误报、不同占位
        文本（实测 4 处：`src/rules/engine.py`、`tests/rules/test_security001_regression.py`
        的配置键常量）。任何"现成副本"（主线版 / pre-share 版）都与改写后的文本对不上，
        交付仓 CI 的 `--check` 会开盒即红。基线属于"生成物"：唯一正确的来源就是 T' 内容。

        三个 fail-closed：缺文件（CI --check 会以 exit 2 判红）、列入 OVERRIDE_FILES
        （取副本与本机制互相矛盾）、本机工具版本 ≠ 仓库锁定版本（生成的基线会被 CI
        以 exit 2 判为版本不一致；根因是 PATH/venv 里装的不是 pyproject 锁的那只）。
        """
        rel = ".secrets.baseline"
        if not self._baseline_precheck(built, rel):
            return
        pinned_version = str(json.loads(built[rel][1]).get("version", ""))
        fresh = self._rescan_baseline(built, rel)
        if fresh is None or not self._check_version(fresh, pinned_version):
            return
        # `generated_at` 是 detect-secrets 打的墙钟时间戳（baseline.py:78），直接沿用会让
        # 同源树两次构建产出**不同 tree hash** —— A5 幂等判红（实测 2a1c2c8e ≠ 9693dfc9）。
        # 基线内容已完全由 T' 决定，唯一的不确定量在此消掉：取被重生成那份的时间戳。
        # （该字段 detect-secrets 只写不读，取谁都不影响 `--check` 与 hook 的比对。）
        fresh["generated_at"] = json.loads(built[rel][1]).get("generated_at")
        findings = sum(len(v) for v in fresh["results"].values())
        built[rel] = (
            built[rel][0],
            json.dumps(fresh, indent=2, ensure_ascii=False) + "\n",
            "secrets-baseline-regen",
            None,
        )
        self.report["actions"][rel] = (
            f"secrets-baseline-regen（{findings} findings / {len(fresh['results'])} files）"
        )

    # -- 验证（M1.2 前置）-------------------------------------------------------
    def _classify(self, built: dict[str, BuildEntry], path: str) -> str:
        """把单个路径归类为 t_only / o_only / equal / diff。"""
        in_built, in_oracle = path in built, path in self.oracle
        if in_built != in_oracle:
            return "t_only" if in_built else "o_only"
        same = self._resolve_sha(built[path]) == self.oracle[path][1]
        return "equal" if same else "diff"

    def verify(self, built: dict[str, BuildEntry]) -> dict[str, list[str]]:
        buckets: dict[str, list[str]] = {"equal": [], "diff": [], "t_only": [], "o_only": []}
        for path in sorted(set(built) | set(self.oracle)):
            buckets[self._classify(built, path)].append(path)
        return buckets


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="构建脱敏交付树 T'")
    ap.add_argument("--source", default="HEAD")
    ap.add_argument("--out", default=None, help="staging 目录（可选）")
    ap.add_argument("--report", default="output/delivery-build-report.json")
    ap.add_argument("--verify", action="store_true", help="附加与 a0aedc7 的逐 blob 对比")
    ap.add_argument("--quiet", action="store_true")
    return ap.parse_args(argv)


def _produce(args: argparse.Namespace) -> tuple[DeliveryBuilder, dict[str, BuildEntry], str]:
    """跑完整构建链路：账本核对 → 构建 → 票号扫描 → 基线重生成。

    账本前提校验用 **ORACLE_REF**（"当前 oracle"语义），不用 ORACLE_PINNED_REF ——
    后者是"上一次真实发布快照"，专供携带面；两者语义不同，不能混用。
    详见 ORACLE_PINNED_REF 处注释里的实测反例。
    """
    b = DeliveryBuilder(args.source)
    for problem in ledger_violations_against_oracle(set(b.oracle)):
        b._fail(problem)
    built = b.build()
    b.scan_unknown_tickets(built)
    b.regen_secrets_baseline(built)
    required = P.MUST_INCLUDE | P.CARRIED_FROM_REMOTE
    missing = sorted(required - set(built))
    if missing:
        b._fail(f"完整性违例：MUST_INCLUDE ∪ CARRIED_FROM_REMOTE 缺失 {missing}")
    return b, built, b.write_tree(built)


def _count_actions(b: DeliveryBuilder, prefix: str) -> int:
    return sum(1 for v in b.report["actions"].values() if str(v).startswith(prefix))


def _paths_by_action(built: dict[str, BuildEntry], action: str) -> list[str]:
    return sorted(p for p, (_, _, a, _) in built.items() if a == action)


def _summarise(
    b: DeliveryBuilder, built: dict[str, BuildEntry], tree: str, source: str
) -> dict[str, Any]:
    return {
        "source": source,
        "tree": tree,
        "file_count": len(built),
        "excluded": _count_actions(b, "exclude"),
        "renamed": _count_actions(b, "rename"),
        "overridden": _paths_by_action(built, "override"),
        "rewritten": _paths_by_action(built, "token-rewrite"),
        "verbatim": _paths_by_action(built, "verbatim"),
        "errors": b.report["errors"],
    }


def _print_detail(v: dict[str, list[str]]) -> None:
    print(
        f"vs oracle: equal {len(v['equal'])}, diff {len(v['diff'])}, "
        f"T'-only {len(v['t_only'])}, oracle-only {len(v['o_only'])}"
    )


def _print_summary(summary: dict[str, Any], report_path: Path) -> None:
    print(f"tree: {summary['tree']}")
    print(
        f"files: {summary['file_count']}  (exclude {summary['excluded']}, "
        f"rename {summary['renamed']}, rewrite {len(summary['rewritten'])}, "
        f"override {len(summary['overridden'])})"
    )
    v = summary.get("verify_vs_oracle")
    if v:
        _print_detail(v)
    for e in summary["errors"][:20]:
        print(f"ERROR: {e}")
    if len(summary["errors"]) > 20:
        print(f"… 共 {len(summary['errors'])} 条错误，详见 {report_path}")


def _write_report(report_path: Path, summary: dict[str, Any], b: DeliveryBuilder) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    full_report = {**summary, "actions": b.report["actions"]}
    report_path.write_text(
        json.dumps(full_report, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    b, built, tree = _produce(args)
    summary = _summarise(b, built, tree, args.source)
    if args.verify:
        summary["verify_vs_oracle"] = b.verify(built)

    report_path = Path(args.report)
    _write_report(report_path, summary, b)
    if args.out:
        b.emit_dir(built, Path(args.out))
    if not args.quiet:
        _print_summary(summary, report_path)
    return 2 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
