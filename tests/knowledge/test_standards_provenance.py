"""#63：规范库**出处清单**（`data/standards/production/standards_provenance.json`）的锁面。

## 这批锁什么

issue #63 的原文问题是"入库 143 条无法复现，而 135 的下界连 143→132 的缩水都看不见"。
处置（AC4 路线，因为源 PDF 未入库、文本层严重交错，提取**做不到**全自动）是把
"哪些规则能由登记输入复现、哪些不能、不能的每条理由是什么"写成一份**入库的清单**，
由 `scripts/gen_standards_provenance.py` 生成。

本文件负责三件事，缺一不可：

1. **清单说的是现实**（A 组）：入库清单与当场重算逐字节相等 —— 等价于把
   `python scripts/gen_standards_provenance.py --check` 收进 CI，但红在具体的键上，
   而不是红在"某条命令 exit 1"。
2. **清单是确定的**（B 组，AC1）：同一棵树重跑两次产物 byte 一致。这条不是形式检查——
   清单曾把"本机有没有那份 PDF"写进去（`present_on_this_machine`），那会让
   fresh checkout 上 `--check` **必然不等**（我机器上 true / CI 上 false），
   即把一条真门禁做成依赖宿主环境的假门禁（本仓在 `NO_PROXY`、`core.hooksPath` 踩过同形坑）。
   故除了跑 `--stability`，还直接把"不许出现宿主状态字段"写成断言。
3. **判据真的会红**（C 组）：在临时树里逐个制造不合格形态（孤儿没理由、清单陈旧、
   可复现的规则被从库里删掉、登记输入缺失），验证 `--write/--check` 各自 exit 1 且点名下一步；
   并验证"补上理由后即转绿"。**只有红路径的判据等于没有判据**（Delphi 式自审：
   它同时是"永不红"的伪装）。

判据（人工复核时）：
    python scripts/gen_standards_provenance.py --check      # 清单 == 现实
    python scripts/gen_standards_provenance.py --stability   # 重跑两次 byte 一致
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.knowledge.conftest import (
    HAS_REAL_STANDARDS,
    HAS_TRACKED_STANDARDS,
    SKIP_REASON_NOT_TRACKED,
    SKIP_REASON_REAL_STANDARDS,
)
from tests.knowledge.standards_fixtures import (
    MIN_RULES,
    PRODUCTION_DIR,
    PROVENANCE_FILE,
    production_files,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PROVENANCE_SCRIPT = REPO_ROOT / "scripts" / "gen_standards_provenance.py"
PARSE_SCRIPT = REPO_ROOT / "scripts" / "parse_standards.py"

#: C 组夹具用的**合成**源文本（形状取自真实规范库，内容是假规则）。
#: 为什么用合成文本而不是仓库那份 `docs/规范库内容.txt`：C 组要制造"入库文件与重跑不符"
#: 的多种形态，必须能自由增删条目；拿真数据做夹具会把这些测试变成"改真数据"的前置。
FAKE_SOURCE = """=== 第 1 页 ===
2.1. 集合处理
【J000001】强制：夹具规则甲
说明：这是合成夹具，不对应任何真实规范。
【J000002 】推荐：夹具规则乙
5. 数据校验
5.1. 校验跨信任边界传递的不可信数据
说明：所有外部输入都要校验。
"""

#: 本清单里**只允许**记仓库事实的字段；出现宿主状态字段 = 换机必不等（见模块 docstring 第 2 条）。
FORBIDDEN_HOST_STATE_KEYS = ("present_on_this_machine", "mtime", "generated_at", "timestamp")


def _load_script(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, f"无法加载 {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def provenance() -> dict[str, Any]:
    assert PROVENANCE_FILE.is_file(), (
        f"出处清单缺失：{PROVENANCE_FILE}——生成：python scripts/gen_standards_provenance.py --write"
    )
    loaded: dict[str, Any] = json.loads(PROVENANCE_FILE.read_text(encoding="utf-8"))
    return loaded


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_NOT_TRACKED + "（出处清单描述的是分发面里的库）",
)
class TestManifestIsWhatRealitySays:
    """A 组：入库那份清单必须与**当场重算**逐字节相等。"""

    def test_input_lists_come_from_the_script_registry(self, provenance: dict[str, Any]) -> None:
        """清单的 registered/unregistered 输入表必须与脚本登记表**一一对应**（走查 B2）。

        清单是生成的，但"哪些输入算登记"的唯一事实源是 `REGISTERED_INPUTS`/
        `UNREGISTERED_INPUTS` 常量。没有这条核对，两处可以静默漂移——比如有人手工
        往清单里塞一条登记输入、或脚本登记表改了清单却没重生成，`--check` 的哈希
        比对发现不了"多/少一条"以外的结构差异。
        """
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_registry")
        assert [str(i["path"]) for i in provenance["registered_inputs"]] == list(
            module.REGISTERED_INPUTS
        )
        assert [str(i["path"]) for i in provenance["unregistered_inputs"]] == list(
            module.UNREGISTERED_INPUTS
        )

    def test_committed_manifest_matches_a_fresh_build(self, provenance: dict[str, Any]) -> None:
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_fresh")
        rebuilt = module.serialize(
            module.build_manifest(REPO_ROOT, PRODUCTION_DIR, module.REGISTERED_INPUTS)
        )
        committed = PROVENANCE_FILE.read_text(encoding="utf-8")
        assert committed == rebuilt, (
            "入库的出处清单与现实不一致 ⇒ 规范库、登记输入或登记表变过而清单没重生成。"
            "修复：python scripts/gen_standards_provenance.py --write 后连清单一起提交"
        )
        assert provenance["schema"] == module.SCHEMA, "清单 schema 常量变了却没重生成入库那份"

    def test_shipped_counts_agree_with_the_files_on_disk(self, provenance: dict[str, Any]) -> None:
        """清单的 `shipped_count` 必须等于磁盘 JSON 实际条数（两份都要）。

        这是把 `MIN_RULES` 从"余量"改成"实测值"之后**必须同时存在**的另一半：
        下界管"不许少"，本条管"账实相符"，否则谁往库里加规则而清单不动，
        清单就成了替陈旧数字作证的文件。
        """
        on_disk = {
            path.name: json.loads(path.read_text(encoding="utf-8"))["rules"]
            for path in production_files()
        }
        assert set(on_disk) == set(provenance["files"]), (
            f"production 里的规范文件与清单条目不吻合：磁盘 {sorted(on_disk)} "
            f"vs 清单 {sorted(provenance['files'])}"
        )
        for name, rules in on_disk.items():
            entry = provenance["files"][name]
            assert entry["shipped_count"] == len(rules), (
                f"{name}: 清单记 {entry['shipped_count']} 条，磁盘上 {len(rules)} 条 ⇒ 清单陈旧"
            )
            assert name in MIN_RULES, f"{name} 不在 MIN_RULES 里 ⇒ 它躲过了条数下界守卫"
            assert len(rules) == MIN_RULES[name], (
                f"{name}: 磁盘 {len(rules)} 条 ≠ MIN_RULES {MIN_RULES[name]} 条。"
                "MIN_RULES 自 #63 起是实测值，不是余量 ⇒ 改数据必须同步改下界并重生成清单"
            )

    def test_registered_input_is_tracked_and_hashed(self, provenance: dict[str, Any]) -> None:
        """登记输入必须**在索引里**且 sha256 与磁盘相符。

        "可复现"这句话的前提是输入拿得到。清单曾记录的两份 PDF **未入库**，
        这正是那批入库独有规则无法逐字复核的原因，所以它们只能待在
        `unregistered_inputs` 里（`git_tracked` 必须为 false，谎称已入库就是清单造假）。
        复核必须用与生成器**同一个** `_sha256`（LF 归一）：本地另写一份裸
        `sha256(read_bytes())` 会在 LF/CRLF 检出差异上分叉（2026-10-06 CI 实测）。
        """
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_hash")

        assert provenance["registered_inputs"], "清单没有登记输入 ⇒ '可复现'无主语"
        for item in provenance["registered_inputs"]:
            rel = str(item["path"])
            path = REPO_ROOT / rel
            # 登记输入既可以是单文件（docs/规范库内容.txt），也可以是目录
            # （data/standards/online-source/docs 的 markdown 原文集）。
            assert path.exists(), f"登记输入不在工作区：{rel}"
            digest = module._sha256(path)
            assert item["sha256"] == digest, f"{rel} 内容与清单哈希不符 ⇒ 输入变过而清单未重生成"
            ls = subprocess.run(
                ["git", "ls-files", "--error-unmatch", "--", rel],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
            )
            # ⚠️ 用退出码判，不比对 stdout：git 默认 `core.quotepath=true` 会把中文路径
            # 输出成 `"docs/\344\273\271..."`，按字符串匹配就会**误判成未跟踪**
            # （本仓在 detect-secrets 枚举面上踩过同一处，见 AGENTS.md）。
            tracked = ls.returncode == 0
            assert tracked == bool(item["git_tracked"]), (
                f"{rel}: 清单记 git_tracked={item['git_tracked']}，git 索引实际={tracked} "
                "⇒ 清单对『输入可拿到』说了假话"
            )
        for item in provenance["unregistered_inputs"]:
            assert not item["git_tracked"], (
                f"{item['path']} 已被登记为『未入库』却在索引里 ⇒ 重生成清单后请把它移入登记输入"
            )

    def test_manifest_carries_no_host_state_keys(self) -> None:
        """清单文本里不许出现宿主状态字段（见模块 docstring 第 2 条）。"""
        text = PROVENANCE_FILE.read_text(encoding="utf-8")
        for key in FORBIDDEN_HOST_STATE_KEYS:
            assert f'"{key}"' not in text, (
                f"出处清单里出现了宿主状态字段 {key!r} ⇒ 它在我机器上生成、"
                "在 fresh checkout 上必然不等，`--check` 会退化成依赖开发机的假门禁"
            )


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestRerunsAreByteIdentical:
    """B 组（AC1）：确定性。同一输入跑两次必须逐字节相同。"""

    def test_stability_mode_is_green_on_the_real_repo(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(PROVENANCE_SCRIPT), "--stability"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"--stability 判红：{proc.stdout} {proc.stderr[-500:]}"
        assert "逐字节相同" in proc.stdout, proc.stdout

    def test_serialize_is_deterministic_in_process(self) -> None:
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_determinism")
        first = module.serialize(
            module.build_manifest(REPO_ROOT, PRODUCTION_DIR, ("docs/规范库内容.txt",))
        )
        second = module.serialize(
            module.build_manifest(REPO_ROOT, PRODUCTION_DIR, ("docs/规范库内容.txt",))
        )
        assert first == second, "同一棵树两次生成不同 ⇒ 清单里混进了非确定性内容"


class _FakeTree:
    """一棵最小可判假的树：`docs/规范库内容.txt` + 一份规范库目录。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.source = root / "docs" / "规范库内容.txt"
        self.standards = root / "data" / "standards" / "production"
        self.manifest = self.standards / "standards_provenance.json"

    def build(self, parse: Any) -> dict[str, list[str]]:
        """按**真解析结果**写入库文件，得到一棵"完全自洽"的树（清单全绿）。

        返回每个文件里的 id，供用例事后增删。
        """
        lines = self.source.read_text(encoding="utf-8").splitlines()
        written: dict[str, list[str]] = {}
        for name, data in (
            ("java_coding_standards.json", parse.parse_java_standards(lines)),
            ("security_standards.json", parse.parse_security_standards(lines)),
        ):
            self.standards.mkdir(parents=True, exist_ok=True)
            (self.standards / name).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            written[name] = [str(r["id"]) for r in data["rules"]]
        return written

    def drop_rule(self, name: str, rule_id: str) -> None:
        """从"入库文件"里删掉一条（模拟静默缩水的最小动作单元）。"""
        path = self.standards / name
        data = json.loads(path.read_text(encoding="utf-8"))
        data["rules"] = [r for r in data["rules"] if str(r["id"]) != rule_id]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_rule(self, name: str, rule_id: str) -> None:
        path = self.standards / name
        data = json.loads(path.read_text(encoding="utf-8"))
        template = dict(data["rules"][0])
        template.update({"id": rule_id, "code": rule_id, "title": f"凭空多出的 {rule_id}"})
        data["rules"].append(template)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture
def fake_tree(tmp_path: Path) -> _FakeTree:
    tree = _FakeTree(tmp_path)
    tree.source.parent.mkdir(parents=True, exist_ok=True)
    tree.source.write_text(FAKE_SOURCE, encoding="utf-8")
    tree.build(_load_script(PARSE_SCRIPT, "g63_parse_for_tree"))
    # 前置守卫：夹具没产出规则的话，下面所有"红/绿"用例都会因空集合恒真而假过。
    for name in ("java_coding_standards.json", "security_standards.json"):
        rules = json.loads((tree.standards / name).read_text(encoding="utf-8"))["rules"]
        assert rules, f"合成夹具产出了空规范库（{name}）——本组用例将无意义"
    return tree


def _run_provenance(module: Any, tree: _FakeTree, *args: str) -> int:
    # int() 不是多余的装饰：`module` 是 importlib 动态加载的 Any，
    # 直接 return 会带出 no-any-return（本仓的类型口径要求显式落回 int）。
    argv = [
        *args,
        "--repo-root",
        str(tree.root),
        "--standards-dir",
        str(tree.standards),
        "--manifest",
        str(tree.manifest),
    ]
    return int(module.main(argv))


@pytest.fixture
def prov(tmp_path: Path) -> Any:
    """独立实例化的清单脚本模块（`monkeypatch` 改全局表不影响真仓库那份）。"""
    return _load_script(PROVENANCE_SCRIPT, f"g63_provenance_{tmp_path.name}".replace("-", "_"))


class TestSubprocessDecodingIsPinned:
    """子进程输出必须按 UTF-8 解码，不能交给宿主 locale（2026-11-16 实测缺陷）。

    `parse_standards.py` 会打印中文/emoji；在 cp936 宿主上 `text=True` 不带
    `encoding` 会用 GBK 解码 UTF-8 字节，reader 线程抛 `UnicodeDecodeError`。
    致命之处是**退出码仍是 0**——判据看起来绿了，只在 stderr 里冒一段 traceback。
    """

    def test_both_subprocess_calls_pin_utf8(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_encoding")
        seen: list[dict[str, Any]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            seen.append(kwargs)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(module.subprocess, "run", fake_run)
        assert module._git_tracked("docs/规范库内容.txt", REPO_ROOT) is True
        module._parse_once(REPO_ROOT / "docs" / "规范库内容.txt")

        assert len(seen) == 2, f"应覆盖两个 subprocess 调用点，实际 {len(seen)} 处"
        for kwargs in seen:
            assert kwargs.get("encoding") == "utf-8", (
                f"子进程输出未按 UTF-8 解码（kwargs={kwargs}）——"
                "cp936 宿主上 reader 线程会抛 UnicodeDecodeError 而退出码仍为 0"
            )
            assert kwargs.get("errors") == "replace", (
                f"子进程输出解码未设 errors=replace（kwargs={kwargs}）"
            )


class TestRegistryIsFailClosed:
    """C 组：登记表不全 / 现实变化时，`--write` 与 `--check` 必须判红并点名下一步。"""

    def test_write_then_check_is_green_when_self_consistent(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """正向：自洽的树 --write 后 --check 必须放行（否则下面的红路径没有参照）。"""
        assert _run_provenance(prov, fake_tree, "--write") == 0
        assert fake_tree.manifest.is_file()
        assert _run_provenance(prov, fake_tree, "--check") == 0

    def test_shipped_only_rule_without_a_reason_is_red(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """入库多出一条、登记表里没有 ⇒ **拒绝写清单**（宁可拦人，不放行说不清来源的规则）。"""
        assert _run_provenance(prov, fake_tree, "--write") == 0
        fake_tree.add_rule("java_coding_standards.json", "J000999")

        assert _run_provenance(prov, fake_tree, "--write") == 1
        out = capsys.readouterr().out
        assert "J000999" in out, out
        assert "UNACCOUNTED_RULES" in out, out

    def test_registering_a_reason_clears_it(
        self, prov: Any, fake_tree: _FakeTree, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """反向（同一处缺陷的"修好就绿"）：补上理由 ⇒ 写清单成功且 id 进了 shipped_only。"""
        fake_tree.add_rule("java_coding_standards.json", "J000999")
        monkeypatch.setitem(
            prov.UNACCOUNTED_RULES,
            "java_coding_standards.json",
            {
                **prov.UNACCOUNTED_RULES.get("java_coding_standards.json", {}),
                "J000999": "夹具：来源未定位",
            },
        )
        assert _run_provenance(prov, fake_tree, "--write") == 0
        manifest = json.loads(fake_tree.manifest.read_text(encoding="utf-8"))
        assert "J000999" in manifest["files"]["java_coding_standards.json"]["shipped_only"]

    def test_rule_dropped_from_shipped_data_is_red(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """能复现的规则被从入库文件里**无声删掉** ⇒ 判红（#63 的原始症状就是这个）。"""
        assert _run_provenance(prov, fake_tree, "--write") == 0
        fake_tree.drop_rule("java_coding_standards.json", "J000001")

        assert _run_provenance(prov, fake_tree, "--check") == 1
        out = capsys.readouterr().out
        assert "J000001" in out and "无声丢掉" in out, out

    def test_stale_manifest_is_red(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """数据变了而清单没重生成 ⇒ `--check` 必须按字节不等报红，而不是"清单存在即绿"。"""
        assert _run_provenance(prov, fake_tree, "--write") == 0
        # 只改现实、不改清单，且给新 id 补上登记理由 —— 这样唯一的不一致就来自清单陈旧本身。
        prov.UNACCOUNTED_RULES = {
            **prov.UNACCOUNTED_RULES,
            "java_coding_standards.json": {"J000888": "夹具：已登记理由"},
        }
        fake_tree.add_rule("java_coding_standards.json", "J000888")

        assert _run_provenance(prov, fake_tree, "--check") == 1
        out = capsys.readouterr().out
        assert "清单与现状不一致" in out, out

    def test_missing_registered_input_is_red_without_traceback(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """登记输入不在 ⇒ 判红并点名缺什么。

        抛 traceback 在门禁里与"跑不起来"同外观，而本仓要的判据是**能读的一行红**。
        """
        fake_tree.source.unlink()
        assert _run_provenance(prov, fake_tree, "--check") == 1
        out = capsys.readouterr().out
        assert "登记输入缺失" in out, out

    def test_missing_shipped_standard_file_is_red(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """入库规范文件被删 ⇒ 同样判红（否则清单会对着半套数据生成"看起来正常"的账）。"""
        (fake_tree.standards / "security_standards.json").unlink()
        assert _run_provenance(prov, fake_tree, "--write") == 1
        out = capsys.readouterr().out
        assert "入库规范缺失" in out, out

    def test_stability_mode_is_green_on_a_fake_tree(
        self, prov: Any, fake_tree: _FakeTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """`--stability` 在夹具树上也必须绿 ⇒ 证明它测的是脚本，不是本仓那批数据。"""
        assert _run_provenance(prov, fake_tree, "--stability") == 0
        assert "逐字节相同" in capsys.readouterr().out


def _claims_unverifiable_verification(reason: object) -> bool:
    """理由是否**为空**——空理由等于替一条复现不出的规则不作任何交代。

    单独成一个判据（而不是与"声称已核实"合并成"不合格"）是为了让违规说明能区分
    "你什么都没写"与"你写了不该写的话"：两者修法不同，合并后会把信息抹平。
    """
    return not str(reason).strip()


def _claims_content_verified(reason: object) -> bool:
    """理由是否**声称核实过内容**——对本批 id 这是能主张的上限之外的谎话。

    源 PDF 未入库、文本层交错 ⇒ 能主张的上限只有"id 字面串对得上"。
    """
    text = str(reason)
    return "内容已核实" in text or "已逐字核对" in text


def _reason_offences(name: str, entry: dict[str, Any]) -> list[str]:
    """逐条理由判"有没有越权声称核实"，返回违规描述（空列表 = 全部合格）。"""
    offenders: list[str] = []
    for rid, reason in sorted(entry["shipped_only"].items()):
        if _claims_unverifiable_verification(reason):
            offenders.append(f"{name}/{rid}: 理由为空")
        elif _claims_content_verified(reason):
            offenders.append(f"{name}/{rid}: 理由声称已核实内容")
    return offenders


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)
class TestUnaccountedRegistryIsLive:
    """登记表本身的健康度：不许有陈旧条目（替已经不存在的差异作证）。"""

    def test_every_registered_reason_is_still_needed(self, provenance: dict[str, Any]) -> None:
        module = _load_script(PROVENANCE_SCRIPT, "g63_provenance_registry_live")
        for name, reasons in module.UNACCOUNTED_RULES.items():
            entry = provenance["files"][name]
            stale = sorted(set(reasons) - set(entry["shipped_only"]))
            assert not stale, (
                f"{name}: 登记表里这些 id 现在已经能由登记输入复现（或已不在库里）："
                f"{stale} ⇒ 删掉这些理由，否则清单会把'曾经的问题'说成'现在的问题'"
            )

    def test_reasons_do_not_claim_verification_they_cannot_support(
        self, provenance: dict[str, Any]
    ) -> None:
        """每条理由都必须承认"复现不出"，不许写"已核实"。

        源 PDF 未入库、文本层交错 ⇒ 对这些 id 能主张的最多只有"id 字面串对得上"。
        理由若写成"内容已核实"，规范库的审计面就变成一句没法复核的话。
        """
        offenders: list[str] = []
        for name, entry in sorted(provenance["files"].items()):
            offenders.extend(_reason_offences(name, entry))
        assert not offenders, "\n".join(offenders)
