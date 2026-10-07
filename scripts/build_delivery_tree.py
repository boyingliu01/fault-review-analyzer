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
    """ref → {path: (mode, blob_sha)}，不含子模块/ symlink 之外的特判（本仓库无）。"""
    out = git("ls-tree", "-r", ref)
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
    for pat in P.EXCLUDE_PATTERNS:
        if pat.startswith("*"):
            if path.endswith(pat[1:]):
                return True
        elif pat.endswith("*") and "*" not in pat[:-1]:
            if path.startswith(pat[:-1]):
                return True
        elif "*" in pat:
            prefix, _, suffix = pat.partition("*")
            if path.startswith(prefix) and path.endswith(suffix):
                return True
    return any(path == d or path.startswith(d + "/") for d in P.EXCLUDE_DIRS)


class DeliveryBuilder:
    def __init__(self, source_ref: str) -> None:
        self.source_ref = source_ref
        self.src = ls_tree(source_ref)
        self.override_src = ls_tree(P.OVERRIDE_REF)
        self.oracle = ls_tree(ORACLE_REF)
        self.report: dict[str, Any] = {"source": source_ref, "actions": {}, "errors": []}
        # token 引擎预编译
        self._delete = list(P.DELETE_EXACT)
        self._replace = sorted(P.REPLACE_EXACT.items(), key=lambda kv: -len(kv[0]))
        ticket_re = "|".join(sorted(P.TICKET_MAP, key=len, reverse=True))
        self._ticket_rx = re.compile(rf"(?<![0-9])(?:{ticket_re})(?![0-9])")
        self._residual_rx = [(name, re.compile(rx)) for name, rx in P.RESIDUAL_PATTERNS]

    # -- 分类 ---------------------------------------------------------------
    def _renamed(self, path: str) -> str | None:
        for src, dst in P.RENAME_DIRS:
            if path.startswith(src):
                return dst + path[len(src) :]
        return None

    # -- 内容改写 -------------------------------------------------------------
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

    def _fail(self, msg: str) -> None:
        self.report["errors"].append(msg)

    def _scan_residual(self, text: str, path: str) -> list[str]:
        problems: list[str] = []
        for name, rx in self._residual_rx:
            hits = {m.group(0) for m in rx.finditer(text)}
            allow: frozenset[str] = frozenset()
            for apath, aname, avals in P.RESIDUAL_ALLOWLIST:
                if apath == path and aname == name:
                    allow = avals
            bad = sorted(hits - allow)
            if bad:
                problems.append(f"{path}: [{name}] 命中 {bad[:8]}{'…' if len(bad) > 8 else ''}")
        return problems

    # -- 主流程 ---------------------------------------------------------------
    def build(self) -> dict[str, BuildEntry]:
        result: dict[str, BuildEntry] = {}
        trim = P.SPEC_LIBRARY_TRIM
        for path, (mode, sha) in sorted(self.src.items()):
            if is_excluded(path):
                self.report["actions"][path] = "exclude"
                continue
            out_path = self._renamed(path) or path
            if out_path != path:
                self.report["actions"][path] = f"rename→{out_path}"
            if path in P.OVERRIDE_FILES:
                if path not in self.override_src:
                    self._fail(f"override 源缺失：{path} 在 {P.OVERRIDE_REF} 中不存在")
                    continue
                if self.override_src[path][1] == sha:
                    # no-op 覆盖今天不改变任何字节，因此不会报错；但它会在源树此后演进时
                    # 把交付物静默冻结在 pre-share 旧版（那条分支不会跟着主线走）。
                    # 已实测三个此类条目（ci.yml / .gitleaks.toml / gate-8.sh），故 fail-closed。
                    self._fail(
                        f"override 无操作：{path} 在 {P.OVERRIDE_REF} 与源树内容相同——"
                        "保留它会在源树演进后静默把交付物冻结在旧版，请从 OVERRIDE_FILES 删除"
                    )
                    continue
                result[out_path] = (mode, self.override_src[path][1], "override", None)
                continue
            raw = blob(self.source_ref, sha)
            if b"\0" in raw:
                result[out_path] = (mode, sha, "binary-verbatim", None)
                continue
            text = raw.decode("utf-8", errors="surrogateescape")
            if path == trim["path"]:
                if sha != trim["pinned_blob"]:
                    self._fail(
                        f"{path} 内容已演进（{sha[:7]} ≠ 钉住 {trim['pinned_blob'][:7]}），"
                        "裁剪行段失效——需重新推导 keep_ranges（见 delivery_policy.SPEC_LIBRARY_TRIM）"
                    )
                    continue
                lines = text.splitlines(keepends=True)
                text = "".join(
                    "".join(lines[s - 1 : e]) for s, e in trim["keep_ranges"] if e <= len(lines)
                )
                prelude = trim.get("insert_prelude")
                if prelude:
                    text = "\n".join(prelude) + "\n" + text
            new_text, counts = self._apply_file_replace(text, path)
            new_text, more = self._apply_tokens(new_text, path)
            counts.update(more)
            problems = self._scan_residual(new_text, out_path)
            if problems:
                for p in problems:
                    self._fail(f"残扫命中：{p}")
            result[out_path] = (
                mode,
                new_text,
                "token-rewrite" if counts else "verbatim",
                counts or None,
            )
        # override 补漏：交付专属文件（如 githooks/pre-commit）不在 master 树上，
        # 主循环遍历 self.src 不会命中，这里按 policy 补齐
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
    _SHA_ACTIONS = ("override", "binary-verbatim")  # 这些 action 的 content 字段已是 blob sha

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

            def g(*a: str) -> None:
                subprocess.run(["git", *a], env=env, capture_output=True, check=True)

            g("read-tree", "--empty")
            for path, entry in sorted(built.items()):
                sha = self._resolve_sha(entry, path)
                mode = self._fix_mode(path, entry[0])
                g("update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}")
            tree = (
                subprocess.run(["git", "write-tree"], env=env, capture_output=True, check=True)
                .stdout.decode()
                .strip()
            )
        return tree

    def _fix_mode(self, path: str, mode: str) -> str:
        if path.startswith(P.EXEC_BIT_DIRS) and path.endswith(".sh"):
            return "100755"
        return mode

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
            if self._fix_mode(path, entry[0]) == "100755":
                fp.chmod(0o755)

    # -- 交付树自洽：密钥基线重生成 ---------------------------------------------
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
        if rel not in built:
            self._fail(
                f"T' 缺 {rel}：交付仓 security job 的 `--check` 会以 exit 2 判红。"
                "它必须由本构建器在 T' 内容上重生成，不得排除。"
            )
            return
        if rel in P.OVERRIDE_FILES:
            self._fail(
                f"{rel} 不得列入 OVERRIDE_FILES：取现成副本与本重生成机制互相矛盾，"
                "且交付侧改写会使副本哈希失效"
            )
            return
        pinned_version = str(json.loads(built[rel][1]).get("version", ""))
        try:
            exe = GS._find_detect_secrets()
            with tempfile.TemporaryDirectory(prefix="tprime-secrets-scan-") as td:
                self._write_files(built, Path(td))
                fresh = GS.scan_tree(Path(td), exe)
        except SystemExit as e:  # scan_tree / _find_detect_secrets 的 fail-closed 出口
            self._fail(f"{rel} 重生成失败：{e}")
            return
        fresh_version = str(fresh.get("version", ""))
        if fresh_version != pinned_version:
            self._fail(
                f"detect-secrets 版本不一致：本机 {fresh_version} ≠ 仓库锁定 {pinned_version}。"
                '请用项目 venv 重建（pip install -e ".[dev]"），否则交付基线会被 CI 判 exit 2'
            )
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
    def verify(self, built: dict[str, BuildEntry]) -> dict[str, list[str]]:
        t_only: list[str] = []
        o_only: list[str] = []
        equal: list[str] = []
        diff: list[str] = []
        for path in sorted(set(built) | set(self.oracle)):
            if path in built and path not in self.oracle:
                t_only.append(path)
            elif path not in built and path in self.oracle:
                o_only.append(path)
            else:
                mine = self._resolve_sha(built[path])
                theirs = self.oracle[path][1]
                (equal if mine == theirs else diff).append(path)
        return {"equal": equal, "diff": diff, "t_only": t_only, "o_only": o_only}


def main() -> int:
    ap = argparse.ArgumentParser(description="构建脱敏交付树 T'")
    ap.add_argument("--source", default="HEAD")
    ap.add_argument("--out", default=None, help="staging 目录（可选）")
    ap.add_argument("--report", default="output/delivery-build-report.json")
    ap.add_argument("--verify", action="store_true", help="附加与 a0aedc7 的逐 blob 对比")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    b = DeliveryBuilder(args.source)
    for problem in ledger_violations_against_oracle(set(b.oracle)):
        b._fail(problem)
    built = b.build()
    b.scan_unknown_tickets(built)
    b.regen_secrets_baseline(built)

    missing = sorted(P.MUST_INCLUDE - set(built))
    if missing:
        b._fail(f"完整性违例：MUST_INCLUDE 缺失 {missing}")

    tree = b.write_tree(built)
    summary = {
        "source": args.source,
        "tree": tree,
        "file_count": len(built),
        "excluded": sum(1 for v in b.report["actions"].values() if v == "exclude"),
        "renamed": sum(1 for v in b.report["actions"].values() if str(v).startswith("rename")),
        "overridden": sorted(p for p, (_, _, a, _) in built.items() if a == "override"),
        "rewritten": sorted(p for p, (_, _, a, c) in built.items() if a == "token-rewrite"),
        "verbatim": sorted(p for p, (_, _, a, c) in built.items() if a == "verbatim"),
        "errors": b.report["errors"],
    }
    if args.verify:
        summary["verify_vs_oracle"] = b.verify(built)

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    full_report = {**summary, "actions": b.report["actions"]}
    report_path.write_text(
        json.dumps(full_report, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )
    if args.out:
        b.emit_dir(built, Path(args.out))

    if not args.quiet:
        v = summary.get("verify_vs_oracle")
        print(f"tree: {tree}")
        print(
            f"files: {summary['file_count']}  (exclude {summary['excluded']}, "
            f"rename {summary['renamed']}, rewrite {len(summary['rewritten'])}, "
            f"override {len(summary['overridden'])})"
        )
        if v:
            print(
                f"vs oracle: equal {len(v['equal'])}, diff {len(v['diff'])}, "
                f"T'-only {len(v['t_only'])}, oracle-only {len(v['o_only'])}"
            )
        for e in summary["errors"][:20]:
            print(f"ERROR: {e}")
        if len(summary["errors"]) > 20:
            print(f"… 共 {len(summary['errors'])} 条错误，详见 {report_path}")
    return 2 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
