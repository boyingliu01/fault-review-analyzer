"""零读者资产门禁的锁面（#43 自述的根治口径 / #34）。

`scripts/scan_zero_reader_assets.py` 是那个"靠人想起来 grep 是做不完的"的长期化。
本文件让它变成**可判假**的门禁，而不是又一个摆设。锁四件事：

1. **存量不新增**：扫描结果里不得出现 `KNOWN_DEAD_MODULES` 之外的 A 类零读者模块。
   新增即红——新长出来的零读者资产必须当场处置（删或接线），不许往清单里加一行。
2. **账本不陈旧**：`KNOWN_DEAD_MODULES` 里的条目必须**真的仍是零读者**。
   有人处置了却没销账 ⇒ 红（账本开始说谎，下一个人会照着它做错决定）。
3. **上限不增长**：清单长度 ≤ `_MAX_KNOWN_DEAD_MODULES`（照 #9 门禁的等值/上限断言）。
4. **判据本身没被削**：脚本必须真的实现"零读者"判定，而不是恒返回空。用
   **合成的临时仓库**做双向验证——造一个零读者模块必须被抓到，接上线后必须消失。
   只锁"当前清单为空"是不够的：把脚本改成 `return []` 同样能过。

⚠️ 第 4 条是本文件的核心。前三条只证明"当前没问题"，第 4 条证明"门禁还活着"。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCANNER = REPO_ROOT / "scripts" / "scan_zero_reader_assets.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _write_file(tmp_path: Path, rel: str, text: str) -> None:
    """合成仓库里写一份文件，并让扫描器的读取/词法/import/绑定缓存失效。"""
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    from scripts import scan_zero_reader_assets as scanner

    scanner.refresh()


def _synthetic_scanner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把扫描器的 `REPO_ROOT` 指向合成仓库，返回扫描器模块（判据口径同真实仓库）。"""
    from scripts import scan_zero_reader_assets as scanner

    monkeypatch.setattr(scanner, "REPO_ROOT", tmp_path)
    scanner.refresh()
    return scanner


def _dead_paths(scanner: ModuleType) -> set[str]:
    """跑 A 类判据，返回被判为零读者的路径集合。"""
    return {f.path for f in scanner.scan_dead_modules(scanner._tests_referenced_symbols())[0]}


_SCANNER_PAYLOAD: dict[str, Any] | None = None


def _run_scanner_json() -> dict[str, Any]:
    """跑脚本本体（子进程，与 CI 同口径），取 JSON —— 每进程只跑一次、全部用例共享。

    一次全树扫描 ~30s：此前 5 条测试各自 subprocess 重跑共 ~150s，是单元层
    最大热点（xdist 下同文件固定落同一 worker，缓存命中确定）。退出码语义已
    核实为「blocking 非空 → 1」（main 尾部，--json 分支同样适用），blocking
    字段就在 JSON 里，故一次 --json 运行同时覆盖判绿用例与账本用例，判据不弱化。
    """
    global _SCANNER_PAYLOAD
    if _SCANNER_PAYLOAD is None:
        result = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
            [sys.executable, str(SCANNER), "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.stdout.strip(), f"扫描脚本无输出；stderr={result.stderr}"
        _SCANNER_PAYLOAD = json.loads(result.stdout)
    return _SCANNER_PAYLOAD


class TestHumanReportEncoding:
    """人类可读报告在 cp936 控制台下也必须能打印（2026-11-16 实测缺陷）。

    `--json` 分支不含 emoji，所以 CI 与只用 `--json` 的测试都看不见这个问题：
    Windows 上裸跑脚本会直接 `UnicodeEncodeError: 'gbk' codec can't encode '\u2705'`。
    """

    def test_gbk_console_does_not_crash_on_emoji(self) -> None:
        driver = (
            "import scripts.scan_zero_reader_assets as s\n"
            "s.scan = lambda: s.ScanResult()\n"
            "raise SystemExit(s.main([]))\n"
        )
        result = subprocess.run(  # noqa: S603 - 固定脚本，无用户输入
            [sys.executable, "-c", driver],
            cwd=str(REPO_ROOT),
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "gbk"},
            timeout=60,
        )
        stderr = result.stderr.decode("utf-8", errors="replace")
        assert "UnicodeEncodeError" not in stderr, (
            "脚本没有把 stdio 切到 UTF-8；cp936 控制台下人类可读报告会崩：\n" + stderr[-800:]
        )
        assert result.returncode == 0, stderr[-800:]
        assert "✅" in result.stdout.decode("utf-8", errors="replace"), (
            "人类可读报告缺少预期标记，判据可能已失效"
        )


class TestNoNewDeadModules:
    """① 存量不新增。"""

    def test_scanner_is_green_on_current_tree(self) -> None:
        """当前工作区必须判绿（有任何新增零读者模块即红）。

        判绿 ⟺ blocking 为空（= 脚本退出码 0 的唯一条件，main 尾部），
        与无参子进程运行等价但复用同一份扫描结果，不再为此单独跑 30s。
        """
        payload = _run_scanner_json()
        assert payload["blocking"] == [], (
            "零读者资产扫描判红：\n"
            f"{json.dumps(payload['blocking'], ensure_ascii=False, indent=2)}\n"
            "新增的零读者模块必须当场处置（删除或接线），**不要**往 "
            "KNOWN_DEAD_MODULES 加条目——那正是 #33/#39/#43 拖了三年的原因"
        )

    def test_no_new_dead_modules_beyond_baseline(self) -> None:
        """没有 baseline 之外的新增条目。"""
        payload = _run_scanner_json()
        assert payload["new_dead_module_count"] == 0, f"发现新增零读者模块：{payload['findings']}"


class TestBaselineLedgerIsHonest:
    """②③ 账本不陈旧 + 上限不增长。"""

    def test_baseline_has_no_stale_entries(self) -> None:
        """登记的每条必须仍是零读者（处置了就得销账）。"""
        payload = _run_scanner_json()
        assert payload["stale_known_modules"] == [], (
            f"KNOWN_DEAD_MODULES 里这些条目已不再是零读者模块："
            f"{payload['stale_known_modules']}。请从清单删除对应行——陈旧记账会让"
            "下一个人以为还有豁免面"
        )

    def test_baseline_does_not_exceed_limit(self) -> None:
        """照 #9 门禁的做法：清单长度只减不增。"""
        payload = _run_scanner_json()
        assert len(payload["known_dead_modules"]) <= payload["known_dead_module_limit"], (
            f"存量清单 {len(payload['known_dead_modules'])} 条，超过上限 "
            f"{payload['known_dead_module_limit']}：新增零读者资产必须当场处置"
        )

    def test_baseline_limit_matches_scanner_constant(self) -> None:
        """上限常量与清单条数**等值**（不是"小于等于一个宽松值"）。

        等值断言的作用：删掉一个零读者模块后，必须**同时**把上限调小，
        否则下一个人可以再长回来而不被发现——这正是"上限只减不增"的落地方式。
        """
        from scripts import scan_zero_reader_assets as scanner

        assert len(scanner.KNOWN_DEAD_MODULES) == scanner._MAX_KNOWN_DEAD_MODULES, (
            f"上限 {scanner._MAX_KNOWN_DEAD_MODULES} != 清单 "
            f"{len(scanner.KNOWN_DEAD_MODULES)} 条。清掉一个存量后请把 "
            "_MAX_KNOWN_DEAD_MODULES 同步调小（等值断言防回潮）"
        )

    def test_every_baseline_entry_has_a_reason(self) -> None:
        """每条都要写清判据——空理由的清单等于没有清单。"""
        from scripts import scan_zero_reader_assets as scanner

        empty = sorted(p for p, reason in scanner.KNOWN_DEAD_MODULES.items() if not reason.strip())
        assert not empty, f"KNOWN_DEAD_MODULES 中这些条目没有写明判据：{empty}"

    def test_allowlist_is_empty_or_documented(self) -> None:
        """逃生门（ALLOWLIST）的每条都要有理由；当前目标是空表。"""
        from scripts import scan_zero_reader_assets as scanner

        undocumented = sorted(
            key for key, reason in scanner.ALLOWLIST.items() if not reason.strip()
        )
        assert not undocumented, f"ALLOWLIST 中这些条目没有写明理由：{undocumented}"


class TestCriterionActuallyDetects:
    """④ 判据本身没被削——用合成仓库双向实测。

    没有这一类，脚本被改成 `return []`（或判据被悄悄放宽）也会全绿。
    """

    @staticmethod
    def _write(tmp_path: Path, rel: str, text: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        # 合成仓库被改写 ⇒ 让扫描器的读取/词法缓存失效（否则后续断言看到旧内容）
        from scripts import scan_zero_reader_assets as scanner

        scanner.refresh()

    @staticmethod
    def _scan_synthetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        """把扫描器的 REPO_ROOT/枚举面指向合成仓库，跑真判据。

        每次都 `refresh()`：扫描器带读取/词法缓存（不带就 125 秒/次），而合成仓库在
        同一条测试里会被改写多次，不失效缓存就会拿旧内容断言。

        ⚠️ 用它的测试必须**只调 `scanner` 的函数**，不要在 monkeypatch 生效期间跑
        子进程：子进程会重新 import 本模块，`REPO_ROOT` 回到真实仓库根，于是
        "合成仓库"的断言会对着真仓库跑——实测这正是本轮 `PermissionError` 假失败的来源。
        """
        from scripts import scan_zero_reader_assets as scanner

        monkeypatch.setattr(scanner, "REPO_ROOT", tmp_path)
        scanner.refresh()
        return scanner

    def _seed_synthetic(self, tmp_path: Path) -> None:
        """一个最小可判定仓库：一个零读者模块 + 一个被 src 引用的正常模块。"""
        # 零读者模块：被 tests 引用，src 内无人用
        self._write(
            tmp_path,
            "src/dead.py",
            "class OrphanThing:\n    def run(self) -> int:\n        return 1\n",
        )
        # 正常模块：src 内真的被 import 且被调用
        self._write(
            tmp_path,
            "src/live.py",
            "def live_thing() -> int:\n    return 2\n",
        )
        self._write(
            tmp_path,
            "src/consumer.py",
            "from src.live import live_thing\n\n\ndef go() -> int:\n    return live_thing()\n",
        )
        self._write(
            tmp_path,
            "tests/test_both.py",
            "from src.dead import OrphanThing\nfrom src.live import live_thing\n\n\n"
            "def test_a() -> None:\n"
            "    assert OrphanThing().run() == 1\n"
            "    assert live_thing() == 2\n",
        )

    def test_detects_dead_module(self, tmp_path, monkeypatch) -> None:
        """零读者模块必须被抓到（否则门禁是摆设）。"""
        self._seed_synthetic(tmp_path)
        scanner = self._scan_synthetic(tmp_path, monkeypatch)

        findings = scanner.scan_dead_modules(scanner._tests_referenced_symbols())[0]
        paths = {f.path for f in findings}
        assert "src/dead.py" in paths, f"漏判零读者模块；实测 {paths}"
        assert "src/live.py" not in paths, "有 src/ 读者的模块被误判成零读者"

    def test_wiring_makes_finding_disappear(self, tmp_path, monkeypatch) -> None:
        """接上线（src/ 里出现读者）后必须不再报——反向也不是恒真。"""
        self._seed_synthetic(tmp_path)
        scanner = self._scan_synthetic(tmp_path, monkeypatch)
        # 接线的两种真实形态：符号引用 + 模块 import，各验一次
        self._write(
            tmp_path,
            "src/consumer.py",
            "from src.dead import OrphanThing\nfrom src.live import live_thing\n\n\n"
            "def go() -> int:\n"
            "    return live_thing() + OrphanThing().run()\n",
        )
        findings = scanner.scan_dead_modules(scanner._tests_referenced_symbols())[0]
        assert "src/dead.py" not in {f.path for f in findings}, (
            "接上线后仍报零读者模块——判据恒真，门禁会误伤"
        )

    def test_reexport_is_not_a_reader(self, tmp_path, monkeypatch) -> None:
        """`__init__.py` 的 re-export **不算读者**（#33/#39 的藏法）。"""
        self._seed_synthetic(tmp_path)
        scanner = self._scan_synthetic(tmp_path, monkeypatch)
        self._write(
            tmp_path,
            "src/__init__.py",
            "from src.dead import OrphanThing\n\n__all__ = ['OrphanThing']\n",
        )
        findings = scanner.scan_dead_modules(scanner._tests_referenced_symbols())[0]
        assert "src/dead.py" in {f.path for f in findings}, (
            "re-export 被当成读者了：这会让 #33/#39 那种「用导出符号冒充能力」的形态永远逃过门禁"
        )

    def test_module_import_counts_as_reader(self, tmp_path, monkeypatch) -> None:
        """`from pkg import mod` / `pkg.mod` 形式必须算读者（否则 FastAPI 路由全误报）。"""
        self._seed_synthetic(tmp_path)
        scanner = self._scan_synthetic(tmp_path, monkeypatch)
        self._write(
            tmp_path,
            "src/api/routes/analyze.py",
            "def handler() -> int:\n    return 7\n",
        )
        self._write(
            tmp_path,
            "src/server.py",
            "from src.api.routes import analyze\n\n\ndef boot() -> int:\n    return analyze.handler()\n",
        )
        self._write(
            tmp_path,
            "tests/test_route.py",
            "from src.api.routes.analyze import handler\n\n\n"
            "def test_h() -> None:\n    assert handler() == 7\n",
        )
        findings = scanner.scan_dead_modules(scanner._tests_referenced_symbols())[0]
        assert "src/api/routes/analyze.py" not in {f.path for f in findings}, (
            "以模块 import 形式被使用的模块被误判成零读者——实测这会让 src/api/routes/*.py 全进误报"
        )


class TestBlindSpotFixes:
    """#65：读者判定必须**可归因**，不能只看"名字撞上了"。

    两条形态来自本仓实测（不是假想的反例）：
      · `src/security/prompt_guard.py` 靠 `validate` 顶命（那 4 个文件里的 `validate`
        是它们自己的方法/函数）——**漏判**。
      · `src/i18n/manager.py` 靠 `get`/`t`/`language` 顶命（`dict.get` 与别人的参数名）——**漏判**。
    """

    def test_generic_name_hit_is_not_a_reader(self, tmp_path, monkeypatch) -> None:
        """prompt_guard 形态：同名符号各归各家，撞名不构成读者。"""
        _write_file(
            tmp_path, "src/guard_mod.py", "def validate(text: str) -> str:\n    return text\n"
        )
        # 另一个模块**自己**定义了 validate 并调用它——旧口径会把这条算成读者
        _write_file(
            tmp_path,
            "src/own_validator.py",
            "def validate(text: str) -> str:\n    return text.strip()\n\n\n"
            "def go() -> str:\n    return validate('x')\n",
        )
        _write_file(
            tmp_path,
            "tests/test_guard_mod.py",
            "from src.guard_mod import validate\n\n\ndef test_v() -> None:\n    assert validate('a') == 'a'\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/guard_mod.py" in _dead_paths(scanner), (
            "通用名 validate 仍被当成读者：#65 的漏判形态没修掉"
        )
        # 反向：真接上线（符号 import）后必须消失，否则判据恒真
        _write_file(
            tmp_path,
            "src/own_validator.py",
            "from src.guard_mod import validate\n\n\ndef go() -> str:\n    return validate('x')\n",
        )
        assert "src/guard_mod.py" not in _dead_paths(scanner), "真 import 读者未被识别（判据恒真）"

    def test_parameter_name_hit_is_not_a_reader(self, tmp_path, monkeypatch) -> None:
        """i18n 形态：读者文件里的**同名参数**不是引用（`language` 是它自己的形参）。"""
        _write_file(
            tmp_path,
            "src/unique_name.py",
            "def widget(x: int) -> int:\n    return x\n",
        )
        _write_file(
            tmp_path,
            "src/param_owner.py",
            "def f(widget: int) -> int:\n    return widget + 1\n",
        )
        _write_file(
            tmp_path,
            "tests/test_unique_name.py",
            "from src.unique_name import widget\n\n\ndef test_w() -> None:\n    assert widget(1) == 1\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/unique_name.py" in _dead_paths(scanner), (
            "唯一定义面 + 对方的参数名 = 读者：这是 i18n/manager.py 漏判的第二层"
        )


class TestImportEvidenceParsing:
    """导入语句必须解析成模块路径证据（相对导入与别名 import 都算读者）。

    · `src/rules/engine.py` 用 `from .models import Rule`（相对导入）——旧归一逻辑解析不出
      模块路径，一旦改成只认 import 证据就会**误判**整个 `src/rules/`。
    · `import a.b.c as d` 的读者证据是 `a.b.c`，别名 `d` 不进路径面。
    """

    def test_relative_import_counts_as_reader(self, tmp_path, monkeypatch) -> None:
        """`from .live import x` 必须解析成 `src.pkg.live` 的读者（否则整包误报）。"""
        _write_file(tmp_path, "src/pkg/__init__.py", "")
        _write_file(tmp_path, "src/pkg/live.py", "def thing() -> int:\n    return 3\n")
        _write_file(
            tmp_path,
            "src/pkg/consumer.py",
            "from .live import thing\n\n\ndef go() -> int:\n    return thing()\n",
        )
        _write_file(
            tmp_path,
            "tests/test_live.py",
            "from src.pkg.live import thing\n\n\ndef test_t() -> None:\n    assert thing() == 3\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/pkg/live.py" not in _dead_paths(scanner), (
            "相对导入没被解析成 import 证据：实测会让 src/rules/（from .models import Rule）整包误报"
        )

    def test_aliased_module_import_credits_the_module_not_the_alias(
        self, tmp_path, monkeypatch
    ) -> None:
        """`import a.b.c as d` 的读者证据是 `a.b.c`，别名 `d` 不进路径面。

        两面都锁：① 行为面——只写别名式 import 的消费者必须让 `live.py` 活着（删掉
        `alias.name` 那条登记就会误伤真实读者）；② 结构面——解析结果里不得出现 `d`，
        因为读者面里每个模块路径都带点，别名名永不含点，那条登记是**惰形**的。
        惰形的行本批被两位专家各自读成"幽灵读者"，删掉它比留着解释便宜。
        """
        import ast

        _write_file(tmp_path, "src/pkg/live.py", "def thing() -> int:\n    return 3\n")
        _write_file(
            tmp_path,
            "src/pkg/consumer.py",
            "import src.pkg.live as L\n\n\ndef go() -> int:\n    return L.thing()\n",
        )
        _write_file(
            tmp_path,
            "tests/test_live.py",
            "from src.pkg.live import thing\n\n\ndef test_t() -> None:\n    assert thing() == 3\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/pkg/live.py" not in _dead_paths(scanner), (
            "别名式 import 不计算读者：以 `import x.y as z` 接线的面会被误判成零读者"
        )

        node = ast.parse("import src.pkg.live as L").body[0]
        paths, _syms = scanner._resolve_import("src/pkg/consumer.py", node)
        assert paths == {"src.pkg.live"}, f"别名解析进了路径面（惰形行）：{sorted(paths)}"


class TestEntryPointExemptions:
    """入口豁免面必须是"可判假的声明"，不能是"文件里有 `__main__`"。

    · 进程入口（`[project.scripts]` 与 `streamlit run` 的目标）永远没有 import 读者，
      按 import 判会**误判**整个入口面。
    · `test_launch_evidence_must_not_be_a_substring` 由 push 走查提出：启动证据用子串
      匹配时，`src.boot` 会靠文档里的 `src.boot_ext` 买到豁免。本仓**当前无实例**
      （改前后豁免面逐条相同，见 `test_entry_point_face_stays_small_on_real_tree`），
      锁的是方向——误豁免就是漏报。
    """

    def test_declared_entry_point_is_exempt(self, tmp_path, monkeypatch) -> None:
        """`[project.scripts]` 声明的入口不经 import 抵达，不得按"零 import 读者"判死。"""
        _write_file(tmp_path, "pyproject.toml", '[project.scripts]\nboot = "src.boot:main"\n')
        _write_file(tmp_path, "src/boot.py", "def main() -> int:\n    return 0\n")
        _write_file(
            tmp_path,
            "tests/test_boot.py",
            "from src.boot import main\n\n\ndef test_m() -> None:\n    assert main() == 0\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/boot.py" not in _dead_paths(scanner), "声明式入口被误判成零读者"

    def test_main_guard_needs_launch_evidence(self, tmp_path, monkeypatch) -> None:
        """`__main__` 守卫**本身不构成豁免**——必须有人按路径启动它。

        反向也锁：加了启动命令（文档/脚本/CI）才放行。否则任何零读者模块加一段自测
        `if __name__ == "__main__":` 就能自我豁免，入口面会变成新的逃生门。
        """
        _write_file(
            tmp_path,
            "src/standalone.py",
            'def run() -> int:\n    return 5\n\n\nif __name__ == "__main__":\n    print(run())\n',
        )
        _write_file(
            tmp_path,
            "tests/test_standalone.py",
            "from src.standalone import run\n\n\ndef test_r() -> None:\n    assert run() == 5\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        assert "src/standalone.py" in _dead_paths(scanner), (
            "仅凭 __main__ 守卫就豁免：入口面成了零读者模块的逃生门"
        )
        _write_file(tmp_path, "docs/RUN.md", "# 启动\n\n```bash\npython src/standalone.py\n```\n")
        assert "src/standalone.py" not in _dead_paths(scanner), (
            "有文档启动命令的入口仍被判死：豁免面认不出真实入口"
        )

    def test_launch_evidence_must_not_be_a_substring(self, tmp_path, monkeypatch) -> None:
        """启动证据按**整词**命中；"更长的邻居名字"不能替本模块买到豁免。

        形态：`src/boot.py`（模块路径 `src.boot`）带守卫，仓库里唯一的文档只写
        `python -m src.boot_ext`（那是另一个文件 `src/boot_ext.py` 的入口）。
        子串匹配下 `src.boot` 是 `src.boot_ext` 的前缀 ⇒ `src/boot.py` 被误豁免。
        方向要紧：**误豁免 = 漏报**，正是本单要收的那一面，所以两侧都判界。
        """
        _write_file(
            tmp_path,
            "src/boot.py",
            'def main() -> int:\n    return 0\n\n\nif __name__ == "__main__":\n    print(main())\n',
        )
        _write_file(
            tmp_path,
            "src/boot_ext.py",
            'def main() -> int:\n    return 1\n\n\nif __name__ == "__main__":\n    print(main())\n',
        )
        _write_file(
            tmp_path,
            "tests/test_boot.py",
            "from src.boot import main\n\n\ndef test_m() -> None:\n    assert main() == 0\n",
        )
        scanner = _synthetic_scanner(tmp_path, monkeypatch)
        # 邻居的入口被文档记载，本模块没有 ⇒ 本模块仍须判死
        _write_file(tmp_path, "docs/RUN.md", "# 启动\n\n```bash\npython -m src.boot_ext\n```\n")
        assert "src/boot.py" in _dead_paths(scanner), (
            "文档只提到 src.boot_ext，src/boot.py 却靠子串前缀买到豁免：入口面漏报"
        )
        # 反向：整词记载本模块时必须放行（否则界判太紧，真入口被误判）
        _write_file(
            tmp_path,
            "docs/RUN.md",
            "# 启动\n\n```bash\npython -m src.boot_ext\npython src/boot.py\n```\n",
        )
        assert "src/boot.py" not in _dead_paths(scanner), "整词记载的真实入口被判死"

    def test_entry_point_face_stays_small_on_real_tree(self) -> None:
        """真实仓库的豁免面必须**逐条可核**：只允许声明式入口 + 有启动证据的 `__main__` 模块。

        不钉成员数（钉了就会随提交腐烂），改锁"每个成员都能自证身份"。
        """
        from scripts import scan_zero_reader_assets as scanner

        declared = scanner._project_scripts_modules()
        face = scanner._entry_point_modules()
        launch_texts = [
            (REPO_ROOT / f).read_text(encoding="utf-8", errors="ignore")
            for f in scanner._launch_evidence_files()
        ]
        for module in sorted(face - declared):
            rel = f"{module.replace('.', '/')}.py"
            source = (REPO_ROOT / rel).read_text(encoding="utf-8")
            assert 'if __name__ == "__main__"' in source, (
                f"豁免成员 {module} 既不在 [project.scripts] 也没有 __main__ 守卫"
            )
            assert any(module in t or rel in t for t in launch_texts), (
                f"豁免成员 {module} 的启动命令没有任何记载——它只是一段自测代码，不该享受入口豁免"
            )
