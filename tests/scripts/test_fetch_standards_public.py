"""`scripts/fetch_standards_public.py` 的契约测试。

这个脚本是 2150 条在线规范规则的**唯一来源通道**，但它原先零测试（Delphi 走查
AR-02/AR-05）：只要"能跑出东西"就算完成，没有任何东西锁住
① 上游内容变更时**输出方向正确**（不是只有"重跑零差异"的幂等）；
② 上游**结构**变更（删档/改名/整体换版）时**报警而不是静默继续**；
③ 侧边栏解析与文件名映射的边界。

全部测试用**内存/临时目录 + monkeypatch 掉网络**，不访问真实规范库。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "fetch_standards_public.py"


def _load_module() -> Any:
    """按路径加载脚本模块（`scripts/` 不是包，不能直接 import）。"""
    spec = importlib.util.spec_from_file_location("fetch_standards_public", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_protocol_error_is_not_retried(fetcher: Any, monkeypatch: Any) -> None:
    calls: list[str] = []

    def fake_open_https(url: str, **_kwargs: Any) -> Any:
        calls.append(url)
        raise fetcher.ProtocolError("non-https")

    monkeypatch.setattr(fetcher, "open_https", fake_open_https)
    with pytest.raises(RuntimeError, match="协议错误"):
        fetcher._get("http://example.com")
    assert len(calls) == 1


@pytest.fixture()
def fetcher() -> Any:
    return _load_module()


class TestParseSidebar:
    """侧边栏解析：分类归属、首条顶格、非文档行忽略。"""

    def test_parses_categories_and_docs(self, fetcher: Any) -> None:
        text = (
            "* Java开发规范\n"
            "  * [Java语言编码规范](didxr4Z2Fhk.md)\n"
            "  * [安全篇](didDiLnH7n.md)\n"
            "* 数据库规范\n"
            "  * [SQL开发规范](didc7db6N.md)\n"
        )
        entries = fetcher.parse_sidebar(text)
        assert [e.name for e in entries] == ["Java语言编码规范", "安全篇", "SQL开发规范"]
        assert [e.category for e in entries] == ["Java开发规范", "Java开发规范", "数据库规范"]
        assert entries[0].doc_id == "didxr4Z2Fhk"

    def test_first_doc_may_be_flush_left(self, fetcher: Any) -> None:
        """真实侧边栏里第一条文档是**顶格**的（无缩进），不能被漏掉。"""
        entries = fetcher.parse_sidebar("* 分类\n* [首条](a1.md)\n  * [次条](b2.md)\n")
        assert [e.name for e in entries] == ["首条", "次条"]

    def test_ignores_non_doc_lines(self, fetcher: Any) -> None:
        entries = fetcher.parse_sidebar("# 标题\n\n<div>x</div>\n* [有效](c3.md)\n")
        assert [e.name for e in entries] == ["有效"]


class TestResolveFile:
    """文件名映射：既有条目沿用旧名，新文档用渲染层 id。"""

    def test_legacy_entry_keeps_existing_filename(self, fetcher: Any) -> None:
        entry = fetcher.Entry("Java开发规范", "Java语言编码规范", "didxr4Z2Fhk")
        legacy = {"Java语言编码规范": {"file": "119586.md"}}
        assert fetcher.resolve_file(entry, legacy) == "119586.md"

    def test_new_entry_uses_rendered_id(self, fetcher: Any) -> None:
        entry = fetcher.Entry("新分类", "新文档", "didNEW123")
        assert fetcher.resolve_file(entry, {}) == "didNEW123.md"

    def test_legacy_entry_without_file_field_falls_back(self, fetcher: Any) -> None:
        """既有条目缺 `file` 字段时不能崩，回落渲染层 id。"""
        entry = fetcher.Entry("c", "n", "didFALLBACK")
        assert fetcher.resolve_file(entry, {"n": {"docId": "1"}}) == "didFALLBACK.md"

    def test_legacy_entry_with_unsafe_file_falls_back(self, fetcher: Any) -> None:
        entry = fetcher.Entry("分类", "旧文档", "didSAFE123")
        legacy = {"旧文档": {"file": "../../escape.md"}}
        assert fetcher.resolve_file(entry, legacy) == "didSAFE123.md"


class TestContentDigest:
    """指纹：空白差异不算变更，实质差异必须算。"""

    def test_whitespace_only_change_is_same_digest(self, fetcher: Any) -> None:
        assert fetcher.content_digest("a  b\n\nc") == fetcher.content_digest("a b c")

    def test_real_change_changes_digest(self, fetcher: Any) -> None:
        assert fetcher.content_digest("规则甲") != fetcher.content_digest("规则乙")


class TestStructureDrift:
    """结构级漂移：缩水/全丢必须报警，正常不报（AR-02）。"""

    def test_significant_shrink_warns(self, fetcher: Any) -> None:
        legacy = {f"doc{i}": {} for i in range(10)}
        entries = [fetcher.Entry("c", f"doc{i}", f"id{i}") for i in range(3)]
        warnings = fetcher.check_structure(entries, legacy)
        assert warnings, "文档数腰斩必须报警"
        assert any("降到" in w for w in warnings)

    def test_total_loss_warns_loudly(self, fetcher: Any) -> None:
        legacy = {f"doc{i}": {} for i in range(5)}
        warnings = fetcher.check_structure([], legacy)
        assert any("全部失去匹配" in w for w in warnings), warnings

    def test_renamed_doc_warns(self, fetcher: Any) -> None:
        legacy = {f"doc{i}": {} for i in range(50)}
        entries = [fetcher.Entry("c", f"doc{i}", f"id{i}") for i in range(50)]
        entries[0] = fetcher.Entry("c", "改了名的文档", "idX")  # 替换 1 篇（2%，不触发缩水）
        warnings = fetcher.check_structure(entries, legacy)
        assert any("不再出现在目录里" in w for w in warnings), warnings

    def test_stable_structure_has_no_warning(self, fetcher: Any) -> None:
        legacy = {f"doc{i}": {} for i in range(5)}
        entries = [fetcher.Entry("c", f"doc{i}", f"id{i}") for i in range(5)]
        assert fetcher.check_structure(entries, legacy) == []


class TestUpdateDirection:
    """更新方向（AR-05）：上游内容变了 ⇒ 输出必须跟着变。**

    只测"重跑零差异"证明不了这个方向 —— 一个永远不写盘的实现也能零差异通过。
    这里把 `_get` **和** 落盘目录都换成临时实现，完整跑一次 `main()`。
    """

    def _run(
        self, fetcher: Any, tmp_path: Path, upstream: dict[str, str], old_files: dict[str, str]
    ) -> tuple[int, dict[str, str]]:
        """给一批旧文件，跑一次拉取，返回 (退出码, 最终文件内容)。"""
        docs = tmp_path / "docs"
        docs.mkdir()
        for name, body in old_files.items():
            # 旧文件名必须与 legacy 里登记的 `{name}.md` 一致，否则比对时找不到
            # 既有文件，会把"内容没变"误判成"新增/改写"。
            (docs / f"{name}.md").write_text(body, encoding="utf-8")
        # name 与文件名、docId 三者同形，让"既有条目沿用旧名"这条映射可预期。
        legacy = {name: {"file": f"{name}.md"} for name in old_files}
        sidebar = "* 分类\n" + "".join(f"  * [{name}]({name}.md)\n" for name in upstream)

        def fake_get(url: str) -> str:
            if url.endswith("_sidebar.md"):
                return sidebar
            doc_id = url.rsplit("/", 1)[-1].removesuffix(".md")
            return upstream[doc_id]

        fetcher.DOCS_DIR = docs
        fetcher.INDEX_FILE = tmp_path / "docs_index.json"
        fetcher.build_name_map = lambda: legacy  # noqa: PLW0108 - 需替换函数本身
        fetcher._get = fake_get
        code = fetcher.main([])
        result = {p.name: p.read_text(encoding="utf-8") for p in docs.glob("*.md")}
        return code, result

    def test_changed_upstream_content_is_written(self, fetcher: Any, tmp_path: Path) -> None:
        """上游正文改了 ⇒ 本地文件必须变成新内容（不是保持旧内容）。"""
        code, files = self._run(
            fetcher,
            tmp_path,
            upstream={"d1": "新规则正文"},
            old_files={"d1": "旧规则正文"},
        )
        # 单篇语料 1/1 全改会触发"整体换版"告警（退出码 3），这是正确行为；
        # 本用例只锁"写了什么"，退出码由 TestStructureDrift 单独覆盖。
        assert code in (0, 3)
        assert files["d1.md"] == "新规则正文"

    def test_index_records_digest_after_write(self, fetcher: Any, tmp_path: Path) -> None:
        """索引里必须留下**落盘后**正文的指纹，供事后复核来源。"""
        code, _ = self._run(fetcher, tmp_path, upstream={"d1": "正文甲"}, old_files={"d1": "旧"})
        assert code in (0, 3)
        index = json.loads((tmp_path / "docs_index.json").read_text(encoding="utf-8"))
        assert index[0]["sha256"] == fetcher.content_digest("正文甲")

    def test_unchanged_upstream_is_idempotent(self, fetcher: Any, tmp_path: Path) -> None:
        """上游没变 ⇒ 不重复写盘（幂等），且退出 0。"""
        code, files = self._run(
            fetcher, tmp_path, upstream={"d1": "相同正文"}, old_files={"d1": "相同正文"}
        )
        assert code == 0
        assert files["d1.md"] == "相同正文"

    def test_structure_drift_exits_nonzero(self, fetcher: Any, tmp_path: Path) -> None:
        """结构漂移时退出码非零（3），使 CI 能把它当异常而不是"成功刷新"。"""
        legacy = {f"gone{i}": {} for i in range(10)}
        docs = tmp_path / "docs"
        docs.mkdir()
        fetcher.DOCS_DIR = docs
        fetcher.INDEX_FILE = tmp_path / "docs_index.json"
        fetcher.build_name_map = lambda: legacy
        fetcher._get = lambda url: (
            "* 分类\n  * [仅存一篇](d1.md)\n" if url.endswith("_sidebar.md") else "正文"
        )
        assert fetcher.main([]) == 3


class TestContentDrift:
    """内容层漂移（Delphi 走查 TC-02 / FC-01）：结构层看不见的"同名同数、正文全换"。"""

    def test_mass_rewrite_warns(self, fetcher: Any) -> None:
        changed = [f"doc{i}" for i in range(8)]
        warnings = fetcher._warn_mass_rewrite(changed, 10)
        assert warnings, "8/10 篇同时改写必须告警"
        assert any("整体换版" in w for w in warnings)

    def test_few_rewrites_do_not_warn(self, fetcher: Any) -> None:
        """规范库**逐篇**修订是常态：少量改写不该刷噪音。"""
        assert fetcher._warn_mass_rewrite(["doc0", "doc1"], 10) == []

    def test_empty_corpus_does_not_crash(self, fetcher: Any) -> None:
        assert fetcher._warn_mass_rewrite([], 0) == []


class TestPartialFetchSafety:
    """部分拉取必须整批不写盘（TC-03 / FC-02）：残缺比失败更危险。"""

    def test_any_failure_aborts_write(self, fetcher: Any, tmp_path: Path) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "keep.md").write_text("旧内容", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        fetcher.INDEX_FILE = tmp_path / "docs_index.json"
        fetcher.build_name_map = lambda: {"a": {"file": "a.md"}, "b": {"file": "b.md"}}

        def fake_get(url: str) -> str:
            if url.endswith("_sidebar.md"):
                return "* 分类\n  * [a](a1.md)\n  * [b](b2.md)\n"
            if url.endswith("a1.md"):
                return "新内容"
            raise RuntimeError("模拟网络中断")

        fetcher._get = fake_get
        code = fetcher.main([])
        assert code != 0, "有拉取失败必须非零退出"
        assert not (docs / "a.md").exists(), "失败时不得写入任何新文件（避免残缺语料固化）"
        assert not (tmp_path / "docs_index.json").exists(), "失败时不得重建索引"


class TestExitCodeContract:
    """退出码契约（Delphi 走查 TC-03 / FC-01）：3 = 需人工过目，可显式放行。"""

    def test_drift_yields_three(self, fetcher: Any) -> None:
        assert fetcher._final_code(0, ["漂移"]) == 3

    def test_drift_outranks_fetch_failure(self, fetcher: Any) -> None:
        """漂移比"拉取失败"更高优先：两者都在时让人先看漂移。"""
        assert fetcher._final_code(1, ["漂移"]) == 3

    def test_accept_drift_restores_base_code(self, fetcher: Any) -> None:
        assert fetcher._final_code(0, ["漂移"], accepted=True) == 0

    def test_no_drift_keeps_base_code(self, fetcher: Any) -> None:
        assert fetcher._final_code(0, []) == 0


class TestAtomicWrite:
    """崩溃安全（Delphi 走查 TC-04 / FC-03）：写盘中断不得留下混合树。"""

    def test_failure_mid_write_leaves_original_untouched(
        self, fetcher: Any, tmp_path: Path
    ) -> None:
        """模拟第 2 篇写入时抛错：原文件必须保持旧内容，且不残留 .tmp-*。"""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("旧A", encoding="utf-8")
        (docs / "b.md").write_text("旧B", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        fetcher.INDEX_FILE = tmp_path / "docs_index.json"
        entries = [fetcher.Entry("c", "a", "a"), fetcher.Entry("c", "b", "b")]
        pending = [(entries[0], "a.md", "新A"), (entries[1], "b.md", "新B")]

        original = fetcher._stage_entry

        def boom(entry: Any, fname: str, body: str) -> Any:
            if fname == "b.md":
                raise OSError("模拟磁盘写满")
            return original(entry, fname, body)

        fetcher._stage_entry = boom
        with pytest.raises(OSError):
            fetcher._write_all(entries, pending, {})

        assert (docs / "a.md").read_text(encoding="utf-8") == "旧A", "中断时不得改写已成功的文件"
        assert (docs / "b.md").read_text(encoding="utf-8") == "旧B"
        assert not list(docs.glob("*.tmp-*")), "临时文件必须清理干净"
        assert not (tmp_path / "docs_index.json").exists(), "索引必须保持未写"


class TestAcceptDriftEndToEnd:
    """`--accept-drift` 的端到端行为（Delphi 走查 FC-01）：

    此前只测了 `_final_code` 这个纯函数，没人验证**命令行旗标真的传到了那里**。
    一个没人调用的逃生舱等于没有逃生舱。
    """

    def _drifting_run(self, fetcher: Any, tmp_path: Path, argv: list[str]) -> tuple[int, str]:
        docs = tmp_path / "docs"
        docs.mkdir()
        # 既有条目全部失配 ⇒ 触发结构级漂移（check_structure 判据②）
        fetcher.DOCS_DIR = docs
        fetcher.INDEX_FILE = tmp_path / "docs_index.json"
        fetcher.build_name_map = lambda: {f"gone{i}": {} for i in range(10)}
        fetcher._get = lambda url: (
            "* 分类\n  * [新文档](d1.md)\n" if url.endswith("_sidebar.md") else "正文"
        )
        code = fetcher.main(argv)
        return code, (docs / "d1.md").read_text(encoding="utf-8")

    def test_drift_blocks_by_default(self, fetcher: Any, tmp_path: Path) -> None:
        code, body = self._drifting_run(fetcher, tmp_path, [])
        assert code == fetcher.EXIT_DRIFT, "默认遇漂移应返回 3"
        assert body == "正文", "漂移不阻断写盘（数据仍要落地，只是退出码要求人看）"

    def test_accept_drift_flag_reaches_exit_code(self, fetcher: Any, tmp_path: Path) -> None:
        code, _body = self._drifting_run(fetcher, tmp_path, ["--accept-drift"])
        assert code == fetcher.EXIT_OK, "显式放行后应回到 0"

    def test_flag_is_parsed(self, fetcher: Any) -> None:
        """命令行真的认得这个旗标（拼错会 argparse 退出 2，而不是静默忽略）。"""
        assert fetcher._parse_args(["--accept-drift"]).accept_drift is True
        assert fetcher._parse_args([]).accept_drift is False


class TestOnlinePathFailure:
    """在线刷新路径的网络失败处理（FC-01）：不得让异常冒到 CI 之外。"""

    def test_sidebar_failure_returns_fetch_failed_code(self, fetcher: Any, tmp_path: Path) -> None:
        """目录拉不到 ⇒ EXIT_FETCH_FAILED（1），且不写任何文件。"""
        fetcher.DOCS_DIR = tmp_path / "docs"
        fetcher.INDEX_FILE = tmp_path / "idx.json"

        def boom(url: str) -> str:
            raise RuntimeError("模拟上游不可达")

        fetcher._get = boom
        assert fetcher.main([]) == fetcher.EXIT_FETCH_FAILED
        assert not (tmp_path / "idx.json").exists()

    def test_empty_sidebar_is_not_silently_accepted(self, fetcher: Any, tmp_path: Path) -> None:
        """侧边栏解析出 0 条 ⇒ 判 2（站点改版），绝不"清空索引后退出 0"。"""
        fetcher.DOCS_DIR = tmp_path / "docs"
        fetcher.INDEX_FILE = tmp_path / "idx.json"
        fetcher._get = lambda _url: "# 没有任何文档条目\n"
        assert fetcher.main([]) == fetcher.EXIT_EMPTY_DIRECTORY


class TestInterruptedWriteDetection:
    """跨文件替换非事务（TC-03 / FC-02）：中断必须可被发现，而不是静静留着混合树。"""

    def test_leftover_tmp_is_reported(self, fetcher: Any, tmp_path: Path) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / f"a.md.tmp-{os.getpid()}").write_text("半截", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        warnings = fetcher._warn_interrupted_write()
        assert warnings, "残留临时文件必须告警"
        assert any("中断" in w for w in warnings)

    def test_leftover_bak_is_reported(self, fetcher: Any, tmp_path: Path) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / f"a.md.bak-{os.getpid()}").write_text("旧备份", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        assert fetcher._warn_interrupted_write(), "残留备份文件必须告警"

    def test_clean_dir_is_quiet(self, fetcher: Any, tmp_path: Path) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("正常", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        assert fetcher._warn_interrupted_write() == []

    def test_missing_dir_is_quiet(self, fetcher: Any, tmp_path: Path) -> None:
        fetcher.DOCS_DIR = tmp_path / "不存在"
        assert fetcher._warn_interrupted_write() == []

    def test_non_ascii_digit_pid_is_ignored(self, fetcher: Any, tmp_path: Path) -> None:
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "x.tmp-²").write_text("残留", encoding="utf-8")
        fetcher.DOCS_DIR = docs
        assert fetcher._warn_interrupted_write() == []
        fetcher._cleanup_leftovers()
        assert (docs / "x.tmp-²").exists()


def test_replace_with_rollback_restores_on_failure(fetcher: Any, tmp_path: Path) -> None:
    final1 = tmp_path / "a.md"
    final1.write_text("old-a", encoding="utf-8")
    tmp1 = tmp_path / "a.md.tmp-1"
    tmp1.write_text("new-a", encoding="utf-8")
    final2 = tmp_path / "b.md"
    final2.write_text("old-b", encoding="utf-8")
    tmp2 = tmp_path / "b.md.tmp-missing"
    with pytest.raises(FileNotFoundError):
        fetcher._replace_with_rollback([(tmp1, final1), (tmp2, final2)])
    assert final1.read_text(encoding="utf-8") == "old-a"
    assert final2.read_text(encoding="utf-8") == "old-b"
    assert not list(tmp_path.glob("*.bak-*"))


class TestExitCodeInvariants:
    """退出码不变量（Delphi 走查 AR-02）：2 与 3 互斥，且只在代码里断言、不靠注释。"""

    def test_codes_are_distinct(self, fetcher: Any) -> None:
        codes = {
            fetcher.EXIT_OK,
            fetcher.EXIT_FETCH_FAILED,
            fetcher.EXIT_EMPTY_DIRECTORY,
            fetcher.EXIT_DRIFT,
        }
        assert len(codes) == 4, "四个退出码必须互不相同，否则自动化无法区分"

    def test_empty_directory_never_yields_drift(self, fetcher: Any, tmp_path: Path) -> None:
        """没拿到目录时不可能同时"检测到漂移"——两者是互斥结果。

        契约说 2 = 根本没解析出文档，3 = 解析到了但有漂移。这条用真实入口验证：
        目录为空时返回 2，而不是被漂移分支改写成 3。
        """
        fetcher.DOCS_DIR = tmp_path / "docs"
        fetcher.INDEX_FILE = tmp_path / "idx.json"
        fetcher._get = lambda _url: ""
        assert fetcher.main([]) == fetcher.EXIT_EMPTY_DIRECTORY
        assert fetcher.main([]) != fetcher.EXIT_DRIFT
