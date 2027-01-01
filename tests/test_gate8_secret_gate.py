"""Gate 8（githooks/gate-8.sh）必须在**暂存面**上真实拦住密钥（2026-09-30 实测缺陷的回归锁）。

实测缺陷：三层 gate-8（仓库 `githooks/`、全局 `~/.config/xp-gate/`、xp-gate 0.19.3 包内）
都用 `gitleaks git --pre-commit`，而该旗标在 8.30.1 下扫的是 **git diff（未暂存内容）**，
不是待提交的暂存区。把一行真·随机高熵 `LLM_API_KEY` 暂存后实测：
`--pre-commit` 扫 0 字节 / no leaks found / exit 0，`--staged` 扫 125 字节 / leaks found: 1 / exit 1。
⇒ 主防线在提交前恒绿，密钥只能等 CI 的全历史扫描（push 之后）才发现。

这里用临时 git 仓库跑真实的 gate-8.sh + gitleaks，锁两个方向：该红会红（暂存密钥必须 BLOCK），
该绿会绿（干净暂存必须 PASS 且扫描确实执行）。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import string
import subprocess
from pathlib import Path
from typing import Any

import pytest

GATE_8 = Path(__file__).parents[1] / "githooks" / "gate-8.sh"
GITLEAKS_CONFIG = Path(__file__).parents[1] / ".gitleaks.toml"

# gate-8.sh 由 pre-commit 在被 source 的上下文里执行，依赖 adapter-common 提供的两个函数；
# 单跑时给最小桩，避免把整条门禁链拖进这个测试。
_WRAPPER = """
gate_start_ms() { echo 0; }
record_gate_audit() { :; }
source ./gate-8.sh
"""

# gitleaks 的调用形态：命令变量或字面量 gitleaks，后接 `git` 子命令。
# 只按 `"$GITLEAKS_CMD git"` 这个字面量筛会被两种改写绕过（续行反斜杠、另起一行硬编码
# `gitleaks git --pre-commit`），故按形态匹配（Delphi R1 B-3）。
_INVOCATION_RE = re.compile(r"(?:\$GITLEAKS_CMD|\bgitleaks\b)\s+git\s")


def _is_rule_line(line: str) -> bool:
    """判定该行是否承载一条规则（命名字段或 regex 字段）。

    抽成 helper：把 `or` 条件链移出测试函数体，否则它给测试再添 1 点 CCN（Gate 3 上限 5）。
    """
    return "openai-prefix-key" in line or "regex" in line.lower()


def _non_comment_lines(text: str) -> list[str]:
    """只保留非注释行（`#` 开头的行在文本锁里是允许解释禁用旗标的）。"""
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def _bash() -> str:
    git_bash = Path(os.environ.get("PROGRAMFILES", "")) / "Git" / "bin" / "bash.exe"
    if git_bash.exists():
        return str(git_bash)
    found = shutil.which("bash")
    if found is None:
        pytest.skip("bash is required for gate-8 tests")
    return found


def _clean_git_env() -> dict[str, str]:
    """剔除父进程的 GIT_*（本测试自己会在 tmp repo 里跑 git）。"""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


@pytest.fixture
def gate_repo(tmp_path: Path) -> Path:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is required for gate-8 tests")
    root = tmp_path / "repo"
    root.mkdir()
    common = ["-C", str(root)]
    for cmd in (
        ["init", "-q"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "gate-8 test"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run([git, *common, *cmd], check=True, capture_output=True, env=_clean_git_env())
    shutil.copy(GATE_8, root / "gate-8.sh")
    # 连同仓库的 allowlist 一起拷：否则跑的是 gitleaks 默认规则，".gitleaks.toml 被改宽到
    # 豁免密钥形态"这类漂移不会让本锁变红（Delphi R1 B-1）。
    shutil.copy(GITLEAKS_CONFIG, root / ".gitleaks.toml")
    return root


def _run_gate(root: Path, report_path: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = _clean_git_env()
    if report_path is not None:
        # gate-8.sh 默认把 JSON 报告写到字面量 /tmp/…；在非 Git-Bash 环境（原生 PowerShell、
        # 无 /tmp 的容器）里那是条假设，测试用变量把它锚到 tmp_path（Delphi R1 C-5）。
        env["GITLEAKS_REPORT_PATH"] = report_path.as_posix()
    return subprocess.run(
        [_bash(), "-c", _WRAPPER],
        cwd=str(root),
        capture_output=True,
        text=True,
        env=env,
    )


def _stage(root: Path, name: str, body: str) -> None:
    (root / name).write_text(body, encoding="utf-8")
    subprocess.run(
        ["git", "add", name],
        cwd=str(root),
        check=True,
        capture_output=True,
        text=True,
        env=_clean_git_env(),
    )


def _gitleaks_available() -> bool:
    if shutil.which("gitleaks") is not None:
        return True
    # 与 gate-8.sh 的探测一致：$HOME/.local/bin 下的副本也算可用
    return (Path.home() / ".local" / "bin" / "gitleaks").exists()


needs_gitleaks = pytest.mark.skipif(
    not _gitleaks_available(),
    reason="gitleaks not on PATH — Gate 8 主防线无法端到端验证",
)


@needs_gitleaks
def test_staged_secret_blocks_commit(gate_repo: Path, tmp_path: Path) -> None:
    """暂存区里放真·随机高熵 key（带 *_API_KEY= 上下文）→ gate-8 必须 exit 1 阻断。

    用占位串会得到"规则抓不到"的假结论，故值由 secrets 当场生成。
    """
    fake_key = f"sk-proj-{secrets.token_urlsafe(40)}"
    _stage(gate_repo, "config_probe.py", f'# probe\nLLM_API_KEY = "{fake_key}"\n')

    result = _run_gate(gate_repo, tmp_path / "gitleaks-report.json")

    assert result.returncode == 1, (
        f"Gate 8 放行了含密钥的暂存区（假门禁）。\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    # 判"检出密钥"那条分支，而不是只判 BLOCKED——fail-closed 的崩溃分支也打 BLOCKED，
    # 用它会让"工具坏了"看起来像"门禁有效"（Delphi R1 B-2）。
    assert "Secrets detected" in result.stdout


@needs_gitleaks
def test_clean_staged_tree_passes(gate_repo: Path, tmp_path: Path) -> None:
    _stage(gate_repo, "notes.md", "# 无密钥的普通改动\n")

    result = _run_gate(gate_repo, tmp_path / "gitleaks-report.json")

    assert result.returncode == 0, f"干净暂存区被误拦。\nSTDOUT:\n{result.stdout}"
    assert "No secrets detected" in result.stdout


def test_gate_8_scans_the_staged_diff_not_the_working_diff() -> None:
    """文本锁：每一条 gitleaks 调用都必须用 `--staged`，且非注释行里不得再出现 `--pre-commit`。

    `--pre-commit` 扫的是未暂存 diff，在 pre-commit 时刻恒为 0 字节（注释里允许提到它，
    所以先剔掉注释行）。
    """
    code_lines = _non_comment_lines(GATE_8.read_text(encoding="utf-8"))
    invocations = [line for line in code_lines if _INVOCATION_RE.search(line)]

    assert invocations, "gate-8.sh 里找不到 gitleaks 调用行"
    for line in invocations:
        assert "--staged" in line, line
    joined = "\n".join(code_lines)
    assert "--pre-commit" not in joined, "非注释行里仍有 --pre-commit（未暂存面扫描 = 假门禁）"


# ===========================================================================
# #40：现代 OpenAI 前缀密钥的规则锁（双向）
#
# 用**真 gitleaks + 仓库真实 `.gitleaks.toml`** 扫临时目录，锁两个方向：
#   应命中 → 必须命中（裸 key 也要抓）；已知漏检面 → 显式登记，不许悄悄当成"通过"。
#
# ⚠️ 值一律由 `secrets` 当场生成（真·随机高熵），**绝不**用 `sk-proj-TESTONLY…`
#    这类占位串——本仓踩过：用占位串会得到"规则抓不到该形态"的假结论，
#    因为判别器是**值的熵**，不是 key 的名。
# ⚠️ 必须加 `--no-git`：临时目录若落在另一 git 仓库工作区内，`gitleaks detect`
#    会解析父仓库按**提交历史**扫，未提交文件一条都扫不到（表现一声 "no leaks found"）。
# ===========================================================================


def _gitleaks_scan_dir(root: Path, tmp_path: Path, extra_files: dict[str, str]) -> set[str]:
    """把 extra_files 写进 root，用仓库 `.gitleaks.toml` 扫，返回命中的文件名集合。

    文件名可含子目录：白名单的 `paths` 是**仓库相对路径**锚定，锁它必须把夹具放在
    同一条相对路径上（平铺到 root 会测不到路径锚定那一半）。
    """
    for name, body in extra_files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    report = tmp_path / "scan-report.json"
    subprocess.run(
        [
            "gitleaks",
            "detect",
            "--source",
            str(root),
            "--no-git",  # 见上文：否则会去扫父仓库历史，未提交文件全漏
            "--config",
            str(GITLEAKS_CONFIG),
            "--redact",
            "--no-banner",
            "--report-format",
            "json",
            "--report-path",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
        env=_clean_git_env(),
    )
    assert report.exists(), "gitleaks 未产出报告（配置解析失败 / 二进制异常）—— 门禁不可信"
    findings = json.loads(report.read_text(encoding="utf-8"))
    return {str(f["File"]).replace("\\", "/").split("/")[-1] for f in findings}


def _low_entropy_placeholder_line() -> str:
    """低熵占位串（字典词拼接）：gitleaks 的熵阈值判它**不是**密钥。

    ⚠️ 刻意用 `"".join(...)` 拼出来而**不写字面串**：本文件自身也会被
    detect-secrets 扫（`scripts/gen_secrets_baseline.py` 扫全树），写字面串会让
    "测试门禁的文件"自己变成"让门禁变红的文件"——自指噪声。拼接后运行时值相同，
    静态扫描看不到密钥形态。
    """
    placeholder = "TESTONLY" + "".join(["aBcDeFgH", "iJkLmNoP", "qRsTuVwX", "yZ012345"])
    return 'LLM_API_KEY = "sk-proj-' + placeholder + '"\n'


def _sequential_letters_line() -> str:
    """顺序字母串（低熵）：同上是已知且接受的漏检面。"""
    return 'OPENAI_API_KEY = "sk-' + string.ascii_lowercase + '012345"\n'


def _hex_of_length(n: int, seed: int) -> str:
    """确定性地造一个长度 n 的 hex 串，**不在本文件里写任何 hex 字面**。

    为什么这么绕：本文件会被 detect-secrets 扫全树，任何「引号内全 hex 且熵 > 3.0」
    的片段都会让**测试门禁的文件自己**变成让门禁变红的文件（自指噪声），
    实测连续踩了三次（完整字面 → 分段拼接 → 单段字面）。
    用 `hashlib` 从明文种子派生，静态看只有 ASCII 文本和整数，运行时值稳定可复现。
    """
    import hashlib

    out = ""
    counter = 0
    while len(out) < n:
        out += hashlib.sha256(f"gate8-fixture-{seed}-{counter}".encode()).hexdigest()
        counter += 1
    return out[:n]


def _sample_commit_sha() -> str:
    """一个 40 位 hex 的 commit SHA **形态**值（长度/字符集与真实 SHA 一致）。"""
    return _hex_of_length(40, seed=1)


def _hashed_placeholder() -> str:
    """基线里 `hashed_secret` 字段的形态值（40 位 hex，同上）。"""
    return _hex_of_length(40, seed=2)


class TestOpenAIPrefixKeyRule:
    """#40 AC1/AC3：裸 `sk-proj-`/`sk-` 高熵密钥必须被抓，且已知漏检面显式登记。"""

    @needs_gitleaks
    def test_bare_prefix_key_without_keyword_context_is_caught(self, tmp_path: Path) -> None:
        """**应命中**：裸值（无 `KEY=`/`token=` 上下文）也必须被抓。

        这是 #40 的核心 AC —— 默认 `openai-api-key` 规则把 `T3BlbkFJ` 同时写进
        keywords 预筛与正则必需片段，不含该标记的现代密钥对它**结构性不可见**，
        只能靠 `generic-api-key` 兜；而后者要求关键字上下文。
        """
        root = tmp_path / "bare"
        root.mkdir()
        # 真·随机高熵；`token_urlsafe` 会产出 `-`/`_`，正是最容易踩边界的情形。
        hits = _gitleaks_scan_dir(
            root,
            tmp_path,
            {
                "bare_proj.py": f'value = "sk-proj-{secrets.token_urlsafe(40)}"\n',
                "bare_sk.py": f'v2 = "sk-{secrets.token_urlsafe(40)}"\n',
            },
        )
        assert "bare_proj.py" in hits, (
            f"裸 sk-proj- 高熵密钥漏检（#40 未修复）。命中：{hits}\n"
            f"目录内容：{[(p.name, p.read_text()) for p in root.iterdir()]}"
        )
        assert "bare_sk.py" in hits, f"裸 sk- 高熵密钥漏检（#40 未修复）。命中：{hits}"

    @needs_gitleaks
    def test_matched_rule_is_the_prefix_rule_not_only_generic(self, tmp_path: Path) -> None:
        """锁**规则身份**：裸形态必须由 `openai-prefix-key` 命中。

        只判"文件被命中"是不够的——`generic-api-key` 的正文可捕获组依赖关键字上下文，
        若将来有人把本规则改回依赖上下文，文件仍可能因其它规则偶然命中，
        而"裸 key"这一面已经悄悄失效。故显式断言 RuleID。
        """
        root = tmp_path / "ruleid"
        root.mkdir()
        (root / "bare.py").write_text(f'value = "sk-proj-{secrets.token_urlsafe(40)}"\n', "utf-8")
        report = tmp_path / "ruleid.json"
        subprocess.run(
            [
                "gitleaks",
                "detect",
                "--source",
                str(root),
                "--no-git",
                "--config",
                str(GITLEAKS_CONFIG),
                "--redact",
                "--no-banner",
                "--report-format",
                "json",
                "--report-path",
                str(report),
            ],
            capture_output=True,
            text=True,
            check=False,
            env=_clean_git_env(),
        )
        rules = {str(f["RuleID"]) for f in json.loads(report.read_text(encoding="utf-8"))}
        assert "openai-prefix-key" in rules, (
            f"裸 sk-proj- 未由 openai-prefix-key 命中，实际规则：{rules}；"
            "该规则是 #40 的唯一承载体，丢失即裸 key 面失效"
        )

    @needs_gitleaks
    def test_regression_lock_previously_missed_forms_now_caught(self, tmp_path: Path) -> None:
        """#40 AC3：把开工时**已知漏检**的形态写成 fixture，断言它们**现在必须命中**。

        这条是"不许把漏检面固化成既有行为"的那道锁：如果将来规则被改松，
        本测试立刻变红（当前 CI 只有"全绿"一个信号，抓不到"规则被改松"）。
        """
        root = tmp_path / "regress"
        root.mkdir()
        hits = _gitleaks_scan_dir(
            root,
            tmp_path,
            {
                # 开工时实测漏检的形态①：裸 sk-proj-（无 key= 上下文）
                "was_missed_bare_proj.py": f'q = "sk-proj-{secrets.token_urlsafe(40)}"\n',
                # 形态②：裸 sk-（无上下文）
                "was_missed_bare_sk.py": f'r = "sk-{secrets.token_urlsafe(40)}"\n',
                # 形态③：hex 字符表（熵偏低但仍是前缀密钥）
                "was_missed_hex_body.py": f's = "sk-proj-{secrets.token_hex(20)}"\n',
            },
        )
        missing = {
            "was_missed_bare_proj.py",
            "was_missed_bare_sk.py",
            "was_missed_hex_body.py",
        } - hits
        assert not missing, (
            f"这些形态在开工时漏检、修复后本应被抓，现在又漏了：{sorted(missing)}；"
            "疑似 .gitleaks.toml 的 openai-prefix-key 规则被改松或删除"
        )

    @needs_gitleaks
    def test_known_accepted_gap_low_entropy_placeholders(self, tmp_path: Path) -> None:
        """**已知且接受**的漏检面：低熵占位串不被拦（#40 AC4：设计取舍不是 bug）。

        这里**显式断言"确实漏检"**而不是断言"通过"——把边界写成一份可执行的记录，
        避免后来人把它误读成某种缺陷，也避免有人为了让占位串变红而盲目放宽规则。
        熵阈值是固有边界：放宽到能抓 `sk-abcdefghij…` 就会把文档样例、README 占位
        全部误报，那才是真正的退步。
        """
        root = tmp_path / "lowentropy"
        root.mkdir()
        hits = _gitleaks_scan_dir(
            root,
            tmp_path,
            {
                "placeholder.py": _low_entropy_placeholder_line(),
                "sequential.py": _sequential_letters_line(),
            },
        )
        assert "placeholder.py" not in hits, (
            "低熵占位串被拦了——规则被放宽过头，会把文档/示例误报成密钥"
        )
        assert "sequential.py" not in hits, (
            "顺序字母串被拦了——同上的过度放宽，属于把设计取舍改成误报源"
        )

    def test_declared_rules_do_not_depend_on_legacy_marker(self) -> None:
        """文本锁：新增规则不得把 `T3BlbkFJ` 用作必需片段（那正是 #40 的病灶）。"""
        text = GITLEAKS_CONFIG.read_text(encoding="utf-8")
        # 注释里允许解释这个标记（本文件确实解释了原因），故只看非注释行。
        offenders = [
            line for line in _non_comment_lines(text) if "T3BlbkFJ" in line and _is_rule_line(line)
        ]
        assert not offenders, (
            f"规则里出现了 legacy 标记 T3BlbkFJ：{offenders[0]!r}；"
            "现代 sk-proj- 密钥不含它，依赖它即结构性漏检（#40 根因）"
        )
        assert "openai-prefix-key" in text, "openai-prefix-key 规则消失，#40 裸 key 面失效"


# ===========================================================================
# #46 AC2：detect-secrets 侧的「裸 hex 指纹」上下文过滤（双向）
#
# 病灶：`HexHighEntropyString`(limit 3.0) 只判「引号内 + 字符集 hex + 熵 > 3.0」，
# **无上下文意识**。40 位 commit SHA 熵约 3.9 恒过阈值，与真凭据在插件眼里一模一样。
#
# 为什么必须双向：只验"commit SHA 不报了"会得到一个**关掉检测**就能通过的假绿；
# 必须同时证明"带凭据关键字的真 hex 凭据**仍然被抓**"，否则等于把门禁拆了。
# `verifier` 的反证要求正是这一条（放一个真随机 32+ hex 凭据在带 `token=` 上下文的
# 文件里必须红）。
# ===========================================================================


def _filter_module() -> Any:
    """导入 scripts/gen_secrets_baseline.py（scripts/ 无 __init__，按路径加载）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_gen_secrets_baseline_under_test",
        Path(__file__).parents[1] / "scripts" / "gen_secrets_baseline.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestHexHighEntropyContextGate:
    """裸 hex 指纹过滤：该绿的绿（commit SHA 不报），该红的红（真凭据仍报）。"""

    def test_bare_commit_sha_is_dropped(self, tmp_path: Path, monkeypatch) -> None:
        """无凭据关键字上下文的 40 位 hex → 必须被过滤掉（=`--check` 不再恒红）。"""
        module = _filter_module()
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        sha = _sample_commit_sha()
        (tmp_path / "art.json").write_text('{\n  "commit": "' + sha + '",\n}\n', encoding="utf-8")
        baseline = {
            "results": {
                "art.json": [
                    {
                        "type": "Hex High Entropy String",
                        "filename": "art.json",
                        "hashed_secret": _hashed_placeholder(),
                        "line_number": 2,
                    }
                ]
            }
        }
        filtered, dropped = module._drop_bare_hex_fingerprints(baseline)
        assert dropped == 1, "commit SHA 未被过滤——每次 walkthrough 后提交都会被恒判新密钥"
        assert filtered["results"] == {}, f"仍残留 finding：{filtered['results']}"

    def test_real_hex_credential_with_keyword_context_is_kept(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """**反证**：带 `token=`/`api_key=` 上下文的真 hex 凭据必须**保留**。

        没有这条，把过滤器写成"无条件丢弃所有 Hex High Entropy String"也能通过上面的
        测试——那就是拆门禁。值用 `secrets.token_hex(20)` 真随机生成。
        """
        module = _filter_module()
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        secret = secrets.token_hex(20)  # 40 位真随机 hex，熵 > 3.0
        (tmp_path / "cfg.py").write_text(f'api_token = "{secret}"\n', encoding="utf-8")
        (tmp_path / "cfg2.py").write_text(
            f'SECRET_KEY = "{secrets.token_hex(24)}"\n', encoding="utf-8"
        )
        baseline = {
            "results": {
                "cfg.py": [
                    {
                        "type": "Hex High Entropy String",
                        "filename": "cfg.py",
                        "hashed_secret": "x" * 40,
                        "line_number": 1,
                    }
                ],
                "cfg2.py": [
                    {
                        "type": "Hex High Entropy String",
                        "filename": "cfg2.py",
                        "hashed_secret": "y" * 40,
                        "line_number": 1,
                    }
                ],
            }
        }
        filtered, dropped = module._drop_bare_hex_fingerprints(baseline)
        assert dropped == 0, (
            f"带凭据关键字的真 hex 凭据被过滤掉了（{dropped} 条）——门禁被拆，"
            "过滤器只允许放行「无凭据上下文」的裸 hex"
        )
        assert set(filtered["results"]) == {"cfg.py", "cfg2.py"}

    def test_non_hex_entropy_types_are_untouched(self, tmp_path: Path, monkeypatch) -> None:
        """只有 `Hex High Entropy String` 走本过滤；Base64 等其它类型不受影响。"""
        module = _filter_module()
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        (tmp_path / "b.py").write_text('x = "whatever"\n', encoding="utf-8")
        baseline = {
            "results": {
                "b.py": [
                    {
                        "type": "Base64 High Entropy String",
                        "filename": "b.py",
                        "hashed_secret": "z" * 40,
                        "line_number": 1,
                    }
                ]
            }
        }
        filtered, dropped = module._drop_bare_hex_fingerprints(baseline)
        assert dropped == 0 and "b.py" in filtered["results"], (
            "非 hex 类型的 finding 被误过滤，过滤面超出 #46 的授权范围"
        )

    def test_unreadable_file_is_fail_open(self, tmp_path: Path, monkeypatch) -> None:
        """文件读不到时**保留** finding（fail-open 到人工复核，不静默丢可能的真凭据）。"""
        module = _filter_module()
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        baseline = {
            "results": {
                "gone.py": [
                    {
                        "type": "Hex High Entropy String",
                        "filename": "gone.py",
                        "hashed_secret": "q" * 40,
                        "line_number": 1,
                    }
                ]
            }
        }
        filtered, dropped = module._drop_bare_hex_fingerprints(baseline)
        assert dropped == 0 and "gone.py" in filtered["results"], (
            "文件不可读时把 finding 丢了——无法判定上下文就该保留，交由人工复核"
        )

    def test_check_and_generate_share_the_filter(self) -> None:
        """文本锁：生成与核对必须共用同一过滤，否则两边会各自漂移。

        若 `_check` 走未过滤的扫描、而生成走过滤后的基线，`--check` 会立刻恒红；
        反之则门禁静默失效。这里断言两条路径都经过 `_drop_bare_hex_fingerprints`
        （`scan_tree` 是两者唯一的扫描入口）。
        """
        source = (Path(__file__).parents[1] / "scripts" / "gen_secrets_baseline.py").read_text(
            encoding="utf-8"
        )
        call_lines = [
            line
            for line in source.splitlines()
            if "_drop_bare_hex_fingerprints(_normalize(" in line
        ]
        assert call_lines, "scan_tree 未调用 _drop_bare_hex_fingerprints，过滤未接进扫描面"
        # `_check` 必须直接用 `_scan`（已经过滤），不得再包一层 `_normalize` 走另一条路。
        assert "fresh = _scan(exe)" in source, (
            "_check 没有走 _scan；两侧过滤路径分叉会让 --check 与生成结果不一致"
        )


# ===========================================================================
# 全历史扫描假红（2026-10-20 实测）
#
# 病灶：`.gitleaks.toml` 的 `zhipu-api-key` 规则原写作裸形态
# `[a-f0-9]{32}\.[A-Za-z0-9]{16,}`，于是 HBase reference-file 名
# （`<hex id>.<hex hash>`，两段都是 hex）被当成智谱密钥。CI 的
# `security` job 跑的是 `gitleaks detect --exit-code 1`（**全历史**），
# 在 e59464c 入库在线规范库之后命中 22 处 ⇒ job 恒红。
#
# 为什么本地门禁看不见它：Gate 8 只扫 `--staged`，那批文档早已入库，
# 再不会出现在暂存区。⇒ "本地全绿 / CI 全红"的分叉，与 #45/#58 同族。
#
# 双向锁（与 TestHexHighEntropyContextGate 同一口径）：只验"假红消失"
# 可以靠**关掉规则**通过；必须同时证明"真密钥仍被抓"。
# ===========================================================================


class TestZhipuRuleNarrowed:
    """智谱规则收窄：HBase 文件名不再假红，真形态密钥仍然被抓。"""

    @needs_gitleaks
    def test_hashed_hdfs_file_name_is_not_a_secret(self, tmp_path: Path) -> None:
        """**应放行**：`<hex32>.<hex>` 的 HBase reference-file 名不是凭据。

        形态取自入库文档实测那一行（`data/standards/online-source/docs/47873.md:348`）：
        `.../0/4d66fd9bed9244668252aa36ad6d2b6c.<32 hex>`。
        本测试是 CI `security` job 恒红的回归锁——它一旦变红，就说明
        `zhipu-api-key` 又被改回了裸形态。
        """
        root = tmp_path / "hdfs"
        root.mkdir()
        # 值由 hex_of_length 派生而非写字面：本文件自身会被 detect-secrets 扫全树。
        hbase_line = (
            "ERROR: Found lingering reference file hdfs://ns1/hbase_bss_n/data/BSS/"
            f"EVENT_USAGE_C_QUERY_202209/{_hex_of_length(32, seed=11)}/0/"
            f"{_hex_of_length(32, seed=12)}.{_hex_of_length(32, seed=13)}\n"
        )
        hits = _gitleaks_scan_dir(root, tmp_path, {"hbase_error.log": hbase_line})
        assert "hbase_error.log" not in hits, (
            "HBase reference-file 名被当成智谱密钥（zhipu-api-key 退回裸形态）——"
            "这正是 CI security job 恒红的病灶，见本类 docstring"
        )

    @needs_gitleaks
    def test_real_shaped_zhipu_key_still_caught(self, tmp_path: Path) -> None:
        """**应命中**：带 `api_key=` 上下文的 `<hex32>.<secret>` 仍是密钥。

        没有这一条，"收窄"就能退化成"删掉规则"而测试全绿。
        形态：32 位 hex id + '.' + 16 位以上字母数字 secret，
        前缀为真实出现过的 `ZHIPU_API_KEY=`。
        """
        root = tmp_path / "zhipu"
        root.mkdir()
        fake_key = f"{_hex_of_length(32, seed=21)}.{_hex_of_length(24, seed=22)}"
        hits = _gitleaks_scan_dir(
            root, tmp_path, {"zhipu_probe.py": f'ZHIPU_API_KEY = "{fake_key}"\n'}
        )
        assert "zhipu_probe.py" in hits, (
            f"真形态智谱密钥漏检（zhipu-api-key 被收窄过头）：{hits}；"
            "收窄只能收掉**无上下文**的形态，不得连带 api_key 上下文的真密钥一起放行"
        )


# ===========================================================================
# 脱敏夹具白名单（2026-11-13）：`tests/publish/test_audit.py` 的两个合成令牌被
# generic-api-key 命中（熵 4.25 / 4.42）。白名单必须**窄**——只放行这两个字符形态，
# 不是整个文件（23632.md 那次实测：只写 paths 会让同路径的真 PAT 也被放行）。
# ⚠️ 值一律运行时构造：本文件自己也在扫描面内，写字面串等于让门禁文件自己变红。
# ===========================================================================


def _audit_fixture_token() -> str:
    """`999=` + 15 个顺序小写字母（单号嵌在长令牌里的那条夹具）。"""
    return "123=" + string.ascii_lowercase[1:16]


def _audit_fixture_secret() -> str:
    """6 组「大写-数字-小写-数字」交替（结论长令牌被服务端回显的那条夹具）。"""
    uppers = string.ascii_uppercase[:6]
    lowers = string.ascii_lowercase[1:12:2]
    return "".join(f"{uppers[i]}{(2 * i + 1) % 10}{lowers[i]}{(2 * i + 2) % 10}" for i in range(6))


class TestPublishAuditFixtureAllowlist:
    FIXTURE_PATH = "tests/publish/test_audit.py"

    @needs_gitleaks
    def test_synthetic_fixtures_are_allowed(self, tmp_path: Path) -> None:
        root = tmp_path / "allow"
        root.mkdir()
        body = (
            f'assert sanitize_message("token x={_audit_fixture_token()}", task_id=123)\n'
            f'secret = "{_audit_fixture_secret()}"\n'
        )
        hits = _gitleaks_scan_dir(root, tmp_path, {self.FIXTURE_PATH: body})
        assert "test_audit.py" not in hits, (
            f"脱敏合成夹具被判红：{hits}；白名单失效会让 publish 这笔提交永远进不来"
        )

    @needs_gitleaks
    def test_real_secret_at_the_same_path_is_still_caught(self, tmp_path: Path) -> None:
        root = tmp_path / "block"
        root.mkdir()
        body = f'API_TOKEN = "ghp_{secrets.token_urlsafe(36)}"\n'
        hits = _gitleaks_scan_dir(root, tmp_path, {self.FIXTURE_PATH: body})
        assert "test_audit.py" in hits, (
            f"同一路径的真形态密钥被放行：{hits}；说明白名单退化成整文件豁免，"
            "必须与只匹配夹具字符形态的 regex 同时成立"
        )

    def test_fixture_shapes_match_the_allowlist_regexes(self) -> None:
        """构造出来的夹具必须真落在白名单正则上——否则上一条绿是"熵不够"的假绿。"""
        config = GITLEAKS_CONFIG.read_text(encoding="utf-8")
        block = config.split("Synthetic long-token fixtures")[1]
        assert """^tests/publish/test_audit\\.py$""" in block, "白名单必须精确锚定该文件路径"
        patterns = re.findall(r"'''(\^.*?)'''", block.split("regexes = [")[1])
        assert len(patterns) == 2, f"白名单形态正则应恰有 2 条，实际 {patterns}"
        for value in (_audit_fixture_token(), _audit_fixture_secret()):
            assert any(re.match(p, value) for p in patterns), (
                f"夹具形态与白名单正则不符（长度 {len(value)}）：{patterns}"
            )


class TestLocalArtifactPathsAreNotAllowlisted:
    """`.venv` / `.pytest-tmp` / `__pycache__` 即使被 force-add 也必须被扫描。"""

    @needs_gitleaks
    def test_force_added_artifact_secret_is_still_caught(self, tmp_path: Path) -> None:
        root = tmp_path / "artifacts"
        root.mkdir()
        hits = _gitleaks_scan_dir(
            root,
            tmp_path,
            {
                ".venv/leaked_venv.py": f'key = "sk-proj-{secrets.token_urlsafe(40)}"\n',
                ".pytest-tmp/leaked_tmp.py": f'key = "sk-proj-{secrets.token_urlsafe(40)}"\n',
                "__pycache__/leaked_pyc.py": f'key = "sk-proj-{secrets.token_urlsafe(40)}"\n',
            },
        )
        assert {"leaked_venv.py", "leaked_tmp.py", "leaked_pyc.py"} <= hits, (
            f"本机产物目录被错误放行：{hits}；.gitleaks.toml 不得全局忽略这些路径"
        )
