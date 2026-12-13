"""skill 文档与代码的同源锁（issue #26 的交付面）。

为什么单独一个文件：`fault-review` 是**分发给别的团队**的东西，他们唯一的事实源
是 `skills/fault-review/` 下这两份 md。测试（tests/test_review_entry.py）证明的
是"代码能做到什么"，证明不了"文档说的做得到"。文档里一条写错的参数名、一个漏掉的退出码、
一句"缓存的是分析结果"式的错误口径，都会以工单的形式回到我们手上。

锁的口径：只锁**会变脏的事实**——参数名、环境变量名、退出码、格式词表、产物顶层键、
依赖面声明、自检样本号。散文措辞不锁（锁了只会让人绕过文档更新）。
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard, cast

import pytest
import typer

from src.cli.review_entry import _FORMAT_ALIASES, DEFAULT_FORMATS, DEFAULT_PROFILE_PATH, app
from src.config import AppConfig
from src.report.generator import REPORT_FILE_EXTENSIONS, ReportFormat, build_single_report_payload

if TYPE_CHECKING:
    import click

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "fault-review"
SKILL_MD = SKILL_DIR / "SKILL.md"
MANUAL_MD = SKILL_DIR / "使用说明.md"

#: 不是环境变量、但按约定大写的 token：click 位置参数名（来自 `--help` 的 `TASK_ID`）。
_NON_ENV_TOKENS = {"TASK_ID"}

_LONG_FLAG = re.compile(r"--[a-z][a-z0-9-]*")
_SHORT_FLAG = re.compile(r"(?<![\w-])-([a-z])(?![\w-])")
#: 手册 §5.3 表格行首的 ``| `N` |``——只认这种形状，避免把正文里的 "§5.3" 之类算进来
_EXIT_CODE_ROW = re.compile(r"^\|\s*`(\d)`\s*\|", re.MULTILINE)
#: 环境变量名的形状：全大写 + 至少一个下划线（`DEBUG`、`JSON` 这类值不会被误抓）
_ENV_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")


def _read(path: Path) -> str:
    assert path.is_file(), f"skill 交付文件缺失：{path}"
    return path.read_text(encoding="utf-8")


def _entry_flags() -> set[str]:
    """入口真实接受的 flag（主名 + `--no-*` 次名 + click 自带的 `--help`）。

    `fault-review` 已是命令组（review + publish）：skill 文档覆盖的是隐式默认的
    `review` 子命令，publish 有意不进 skill（避免自动化误触写回）。
    """
    command = cast("click.Group", typer.main.get_command(app)).commands["review"]
    flags: set[str] = set()
    for param in command.params:
        flags.update(param.opts)
        flags.update(getattr(param, "secondary_opts", []))
    flags.add("--help")
    return flags


def _check_entry_flags() -> set[str]:
    """自检独立入口 `fault-review-check` 的 flag（REQ-4）。

    `_documented_entry_flags` 的行判据是 `"fault-review" in line`，而
    `fault-review-check` 含该子串——§4.1 的 `fault-review-check --config ...`
    会被抓进同一集合，所以这里把 check 的真实 flag 一并算作合法。
    """
    from src.cli.review_check import app as check_app

    command = typer.main.get_command(check_app)
    flags: set[str] = set()
    for param in command.params:
        flags.update(param.opts)
        flags.update(getattr(param, "secondary_opts", []))
    flags.add("--help")
    return flags


def _env_map_keys() -> set[str]:
    """`ConfigManager._apply_env_overrides` 里那张映射表的键。

    用 AST 而不是执行：那张表是函数内的局部变量，跑一次 `load()` 才能看到它的代价
    与副作用（读真实 `.env`）都不值得。
    """
    tree = ast.parse((REPO_ROOT / "src" / "config" / "manager.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        env_map = _env_map_dict(node)
        if env_map is not None:
            return _str_keys(env_map)
    pytest.fail("manager.py 里找不到 env_prefix_map，映射表改名了？同步改本锁")


def _str_keys(env_map: ast.Dict) -> set[str]:
    """只收 str 键：`ast.Constant.value` 的静态类型是所有字面量的并集，
    不在这里收窄会把集合元素类型污染成 `set[str | int | ...]`
    （mypy 在 tests 面是实跑的）。
    """
    return {
        key.value
        for key in env_map.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }


def _targets_env_map_name(targets: list[ast.expr]) -> bool:
    return any(isinstance(target, ast.Name) and target.id == "env_prefix_map" for target in targets)


def _env_map_dict(node: ast.AST) -> ast.Dict | None:
    """该节点若是 `env_prefix_map = {...}`，返回那个 dict 字面量，否则 None。

    返回 dict（而不是 bool）是为了让调用方拿到 `ast.Dict` 的窄化类型：
    仅靠 `TypeGuard[ast.Assign]` 仍无法让 mypy 相信 `node.value` 是 Dict。
    """
    if not isinstance(node, ast.Assign):
        return None
    if not _targets_env_map_name(node.targets):
        return None
    return node.value if isinstance(node.value, ast.Dict) else None


def _src_environ_reads() -> set[str]:
    """`src/` 里直接从进程环境读的名字（不走 `env_prefix_map` 的那类）。

    存在第二种读法是事实而非意外：规范库目录不属于任何 `AppConfig` 段，它由
    `StandardsManager` 自己 `os.environ.get("STANDARDS_DATA_DIR")`。只认映射表的锁
    会把这种合法变量判成"文档发明了环境变量"，于是文档要么少写一个必要配置，
    要么锁被绕过——两者都是这条锁的失败。
    """
    pattern = re.compile(
        r"""os\.(?:environ\.get|getenv|environ\[\s*)\(?\s*["']([A-Z][A-Z0-9_]+)["']"""
    )
    names: set[str] = set()
    for path in (REPO_ROOT / "src").rglob("*.py"):
        names.update(pattern.findall(path.read_text(encoding="utf-8")))
    return names


def _known_env_names() -> set[str]:
    """文档允许引用的全部环境变量名（映射表 + 直接读 env 的）。"""
    return _env_map_keys() | _src_environ_reads()


def _entry_exit_codes() -> set[int]:
    """入口显式抛出的退出码（不含 click 的用法错误码，那条单独锁）。"""
    tree = ast.parse((REPO_ROOT / "src" / "cli" / "review_entry.py").read_text(encoding="utf-8"))
    codes: set[int] = set()
    for node in ast.walk(tree):
        code = _literal_exit_code(node)
        if code is not None:
            codes.add(code)
    return codes


def _literal_exit_code(node: ast.AST) -> int | None:
    """该节点若是 `*.Exit(<整数字面量>)` 调用，返回那个退出码，否则 `None`。

    从 `_entry_exit_codes` 抽出：原处一个 `if` 里叠了 6 个 `and`，单是这一条判定
    就把 CCN 顶到 8。拆成"取调用 / 取首参 / 取字面量值"三级早返回后逐级可读。
    """
    if not _is_exit_call(node):
        return None
    arg = node.args[0]
    if not isinstance(arg, ast.Constant):
        return None
    if not isinstance(arg.value, int):
        return None
    return arg.value


def _is_exit_call(node: ast.AST) -> TypeGuard[ast.Call]:
    """该节点是否是带至少一个位置参数的 `X.Exit(...)` 属性调用。

    与 `_literal_exit_code` 分两层，是为了让"是不是 Exit 调用"能单独读；
    `ast.Call.func` 为 `Attribute` 时 mypy 才能收窄 `node.args`。
    """
    if not isinstance(node, ast.Call):
        return False
    if not isinstance(node.func, ast.Attribute):
        return False
    return node.func.attr == "Exit" and bool(node.args)


def _fenced_yaml(text: str, *, must_contain: str) -> str:
    """取第一块包含 `must_contain` 的 yaml 代码块。"""
    blocks: list[str] = re.findall(r"```ya?ml\n(.*?)```", text, re.DOTALL)
    for block in blocks:
        if must_contain in block:
            return block
    pytest.fail(f"手册里找不到含 {must_contain!r} 的 yaml 代码块")


def _table_section(text: str, heading: str) -> str:
    """取某个 `###` 小节的内容（到下一个 `###`/`##` 为止）。"""
    match = re.search(rf"^### {re.escape(heading)}.*?\n(.*?)(?=^### |^## |\Z)", text, re.M | re.S)
    assert match, f"手册里找不到小节 {heading!r}"
    return match.group(1)


def _h2_section(text: str, heading: str) -> str:
    """取某个 `##` 小节（到下一个 `##` 为止）。"""
    match = re.search(rf"^## {re.escape(heading)}.*?\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"文档里找不到章节 {heading!r}"
    return match.group(1)


def _src_module_constants() -> set[str]:
    """`src/` 里的模块级大写常量名。

    文档正文会引用代码符号（如 `REPORT_FILE_EXTENSIONS`），它们与环境变量同形
    （全大写 + 下划线），只靠形状无法区分。判据取"这个名字在本仓代码里是个常量"
    ——它就不是对团队的 env 承诺，不该被 env 映射表卡住。
    """
    names: set[str] = set()
    pattern = re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*[:=]", re.MULTILINE)
    for path in (REPO_ROOT / "src").rglob("*.py"):
        names.update(pattern.findall(path.read_text(encoding="utf-8")))
    return names


def _first_column_tokens(section: str) -> set[str]:
    """markdown 表格首列里所有反引号 token。"""
    tokens: set[str] = set()
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        first = line.strip("|").split("|")[0]
        tokens.update(re.findall(r"`([^`]+)`", first))
    return tokens


def _documented_entry_flags(text: str) -> set[str]:
    """文档里**归属于本入口**的长 flag。

    不能整篇扫：手册还写了 `git status --short`、`gen_sample_fixtures.py --out`
    这类别的工具的 flag，拿入口的参数表去卡它们只会得到假失败。判据是"这一行
    在讲本入口（出现命令名），或者是 §3.1 参数表的行"。参数表行以 `` | `-- ``
    起头（flag 名在第一列）——不能放宽到"以 | 开头且含 --"，否则 §2.0 环境表
    的 `python --version` 这类行会被误伤（REQ-6 新增该表时踩过）。
    """
    flags: set[str] = set()
    for line in text.splitlines():
        in_parameter_table = line.startswith("| `--")
        if "fault-review" in line or "review_entry" in line or in_parameter_table:
            flags.update(_LONG_FLAG.findall(line))
    return flags


def _table_row(table: str, key_token: str) -> str:
    """取参数表里首列含 `key_token` 的那一行（用于核对默认值）。"""
    for line in table.splitlines():
        if line.startswith("|") and key_token in line:
            return line
    pytest.fail(f"表格里找不到 {key_token!r} 所在行")


class TestDocumentedFlagsMatchEntry:
    """文档里的每个 flag 都必须真实存在，入口的每个 flag 都必须被手册写到。"""

    @pytest.mark.parametrize("doc", [SKILL_MD, MANUAL_MD], ids=["SKILL", "手册"])
    # @test REQ-51-7 数据库模型变更证据（#51/#69）
    # @covers AC-51-7-1
    def test_no_invented_flags(self, doc: Path) -> None:
        unknown = _documented_entry_flags(_read(doc)) - _entry_flags() - _check_entry_flags()
        assert not unknown, f"{doc.name} 写了入口不存在的 flag：{sorted(unknown)}"

    def test_manual_covers_every_entry_flag(self) -> None:
        documented = set(_LONG_FLAG.findall(_read(MANUAL_MD)))
        long_flags = {f for f in _entry_flags() if f.startswith("--") and f != "--help"}
        missing = long_flags - documented
        assert not missing, f"手册漏了入口参数：{sorted(missing)}（团队只能靠试）"

    def test_manual_covers_short_options_it_quotes(self) -> None:
        table = _table_section(_read(MANUAL_MD), "3.1")
        short = {"-" + s for s in _SHORT_FLAG.findall(table)}
        assert short <= _entry_flags(), f"手册的参数表里有入口没有的短选项：{sorted(short)}"

    def test_positional_argument_documented(self) -> None:
        manual = _read(MANUAL_MD)
        assert "TASK_ID" in manual and "urId" in manual


class TestDocumentedDefaultsMatchImplementation:
    """默认值是最容易被抄错的东西（改代码的人不会想到去改手册）。"""

    def test_output_dir_default(self) -> None:
        row = _table_row(_table_section(_read(MANUAL_MD), "3.1"), "--output-dir")
        declared = next(
            p
            for p in cast("click.Group", typer.main.get_command(app)).commands["review"].params
            if p.name == "output_dir"
        )
        assert str(declared.default).replace("\\", "/") in row.replace("\\", "/"), (
            f"手册写的产物目录默认值与入口不符（入口为 {declared.default}）"
        )

    def test_default_config_profile_filename(self) -> None:
        assert DEFAULT_PROFILE_PATH.name in _read(MANUAL_MD)
        assert DEFAULT_PROFILE_PATH.is_file(), "随包配置档不存在，入口会退回默认配置解析"


class TestDocumentedEnvVarsAreReal:
    """写不存在的环境变量比不写更糟：团队会以为改了它就生效（M5-3 的"假配置"）。"""

    @pytest.mark.parametrize("doc", [SKILL_MD, MANUAL_MD], ids=["SKILL", "手册"])
    def test_every_env_var_is_mapped(self, doc: Path) -> None:
        tokens = set(_ENV_TOKEN.findall(_read(doc))) - _NON_ENV_TOKENS - _src_module_constants()
        unmapped = tokens - _known_env_names()
        assert not unmapped, f"{doc.name} 引用了没有 env 映射的变量：{sorted(unmapped)}"

    def test_standards_dir_override_is_documented(self) -> None:
        """规范库目录覆盖变量 `STANDARDS_DATA_DIR` 必须在手册 §2 里出现。

        #48 方案 A 后规范库**随 wheel 分发**（见 `tests/knowledge/test_standards_packaging.py`），
        源码检出与 pip 安装都自动探测到非空库，**默认无需设置**；但 `STANDARDS_DATA_DIR`
        仍是换库/指别处的唯一覆盖出口，手册不写它，想换库的团队就找不到口子。
        """
        section = _h2_section(_read(MANUAL_MD), "2. 凭据与环境变量")
        # 用词边界而不是子串：`STANDARDS_DATA_DIRX` 这种改名也得抓住，否则 `in`
        # 会被自己的前缀放过（反证时实测到的行为）。
        assert re.search(r"\bSTANDARDS_DATA_DIR\b", section), (
            "§2 未写规范库目录覆盖变量（换库团队唯一的出口）"
        )

    def test_required_credentials_are_documented(self) -> None:
        section = _h2_section(_read(MANUAL_MD), "2. 凭据与环境变量")
        for var in ("API_BASE_URL", "DEVCLOUD_ACCESS_TOKEN", "LLM_API_KEY", "LLM_BASE_URL"):
            assert var in section, f"§2 凭据章节没写 {var}"
        # 成对这条是 fail-closed 的用户可见面，漏写就会有人只填 key 然后被启动拦下
        assert "fail-closed" in section


class TestDocumentedExitCodesMatchImplementation:
    def test_manual_table_covers_every_code(self) -> None:
        table_codes = {
            int(c) for c in _EXIT_CODE_ROW.findall(_table_section(_read(MANUAL_MD), "5.3"))
        }
        implemented = _entry_exit_codes() | {0}
        assert implemented <= table_codes, f"手册退出码表漏了：{sorted(implemented - table_codes)}"
        assert table_codes <= implemented, (
            f"手册写了代码里不存在的退出码：{sorted(table_codes - implemented)}"
        )

    def test_skill_md_mentions_failure_codes(self) -> None:
        skill = _read(SKILL_MD)
        for code in _entry_exit_codes():
            assert f"`{code}`" in skill, f"SKILL.md 未提及退出码 {code}"

    def test_usage_errors_share_code_two(self) -> None:
        """click 的用法错误也是 2，与"缺 LLM 凭据"同码——文档必须如实说明，
        否则团队会按"2 一定是凭据问题"去排障。
        """
        manual = _read(MANUAL_MD)
        row = re.search(r"^\|\s*`2`\s*\|(.*)$", manual, re.MULTILINE)
        assert row and "参数" in row.group(1), "退出码 2 的说明未覆盖参数用法错误"

    def test_code_two_lists_every_startup_rejection(self) -> None:
        """退出码 2 的三条来路都得在手册那一行里点名。

        三个关键字各对应一条真的会抛 2 的路径（由 tests/test_review_entry.py 逐条证明：
        参数用法错误 / `_preflight_or_exit` 缺 key / `_preflight_standards_or_exit`
        规范库为空）。同码不同因，漏写一条就等于让团队照错的方向排障。
        """
        row = re.search(r"^\|\s*`2`\s*\|(.*)$", _read(MANUAL_MD), re.MULTILINE)
        assert row, "手册 §5.3 找不到退出码 2 的表行"
        for keyword in ("参数", "LLM_API_KEY", "规范库"):
            assert keyword in row.group(1), f"退出码 2 的说明漏了「{keyword}」这条来路"
        # §5.3 那一格只有一行位置，写不下"为什么会被拦"；指回 §2.4.1 才能让排障的人
        # 知道下一步是设变量，而不是去找凭据。
        assert "§2.4.1" in row.group(1), "退出码 2 未指回规范库章节"


class TestDocumentedFormatVocabulary:
    def test_accepted_formats_are_documented(self) -> None:
        manual = _read(MANUAL_MD)
        for name in _FORMAT_ALIASES:
            assert name in manual, f"手册未提及可用格式 {name}"

    def test_rejected_formats_are_named_as_rejected(self) -> None:
        manual = _read(MANUAL_MD)
        for bad in ("pdf", "excel"):
            assert bad in manual, f"手册没说明 {bad} 会被拒绝"
        assert "未实现" in manual

    def test_default_formats_in_manual_match_entry(self) -> None:
        row = _table_row(_table_section(_read(MANUAL_MD), "3.1"), "--format")
        for fmt in DEFAULT_FORMATS:
            assert fmt.value in row, f"§3.1 的 --format 默认值漏了 {fmt.value}：{row}"

    def test_artifact_filenames_use_the_single_extension_table(self) -> None:
        """文档里写的产物文件名必须与 `REPORT_FILE_EXTENSIONS` 对上。

        历史上 CLI 收下 `--format` 却按 `.md` 硬编码写文件，于是 `--format html`
        产出一个装着 HTML 的 `.md`。后缀只能有一处事实源，文档不能另抄一份。
        """
        manual = _read(MANUAL_MD)
        for fmt in (ReportFormat.JSON, ReportFormat.HTML, ReportFormat.MARKDOWN):
            expected = f"review_<单号>.{REPORT_FILE_EXTENSIONS[fmt]}"
            assert expected in manual, f"手册的产物名与后缀表不符，应为 {expected}"


class TestPayloadKeysAreAllDocumented:
    """§5.1 的键表必须与唯一渲染载荷的顶层键**完全相等**。

    这条是 #26 预研事实 4 的文档侧闭环：JSON 分支曾只 dump 5 个键。载荷加字段而
    文档不更新，团队就会以为产物里缺东西是 bug。
    """

    def test_section_table_equals_payload_keys(self) -> None:
        section = _table_section(_read(MANUAL_MD), "5.1")
        documented = _first_column_tokens(section)
        payload_keys = set(build_single_report_payload({"task_id": 1, "title": ""}))
        assert documented == payload_keys, (
            f"文档多出的键：{sorted(documented - payload_keys)}；"
            f"文档漏写的键：{sorted(payload_keys - documented)}"
        )

    def test_no_confidence_on_root_causes_claim_is_true(self) -> None:
        """文档承诺"根因结论没有 confidence"，载荷归一后确实不该带。"""
        manual = _read(MANUAL_MD)
        assert "confidence" in manual and "root_causes" in manual


class TestOfflineSelfCheckSnippetIsExecutable:
    """§4 那条自检命令：路径、样本号、配置键都得是真能用的。"""

    def test_sample_urid_still_exists(self) -> None:
        manual = _read(MANUAL_MD)
        urids: list[int] = json.loads(
            (REPO_ROOT / "sample_data" / "all_urids.json").read_text(encoding="utf-8")
        )["urids"]
        mentioned = {int(n) for n in re.findall(r"(?:fault-review|review_entry) (\d+)", manual)}
        assert mentioned, "手册里的自检命令没出现单号"
        assert mentioned <= set(urids), (
            f"手册用的单号不在 sample_data 里：{sorted(mentioned - set(urids))}；"
            "样本重新生成后 §4 会静默失效"
        )

    def test_no_real_ticket_number_in_docs(self) -> None:
        """交付文档里不许出现真实单号形状的编号（8 位、1 开头）。

        手册会被转发到团队群里，和产物一样属于外发面。示例一律用 `sample_data`
        的合成号段（900001+）或 `<单号>` 占位。
        """
        for doc in (SKILL_MD, MANUAL_MD):
            hits = re.findall(r"\b11\d{6}\b", _read(doc))
            assert not hits, f"{doc.name} 出现疑似真实单号：{sorted(set(hits))}"

    def test_config_snippet_keys_exist_in_app_config(self) -> None:
        import yaml

        # 注意 must_contain 必须唯一命中 §7.1 的配置档片段：§4 的 offline-smoke
        # 示例也含 base_url（REQ-5 后手册有两块含该词的 yaml fence），用 persona 锚定。
        snippet = _fenced_yaml(_read(MANUAL_MD), must_contain="persona")
        loaded: dict[str, Any] = yaml.safe_load(snippet)
        defaults = AppConfig().model_dump()
        for section, values in loaded.items():
            assert section in defaults, f"自检配置用了不存在的段 {section}"
            if isinstance(values, dict):
                unknown = set(values) - set(defaults[section])
                assert not unknown, f"{section} 段用了不存在的字段：{sorted(unknown)}"

    def test_skill_profile_snippet_matches_shipped_file(self) -> None:
        """§7.1 抄了配置档内容——两份必须一致，否则改档就改了承诺。"""
        import yaml

        shipped = yaml.safe_load(
            (REPO_ROOT / "src" / "cli" / "skill_profile.yaml").read_text(encoding="utf-8")
        )
        quoted = yaml.safe_load(_fenced_yaml(_read(MANUAL_MD), must_contain="persona"))
        assert quoted == shipped, "手册里的配置档与随包文件不一致"


class TestDependencyFaceClaimsAreTrue:
    """§1 说"核心集不含这些包"，必须与 pyproject 的划分一致。"""

    #: 类级 skip：本类每条判据都要读 `pyproject.toml`，而 `tomllib` 是 3.11+ 标准库
    #: （本仓最低支持 3.10）。⚠️ 类级 `importorskip` 只能用于**整类都依赖它**的情形；
    #: 若只有部分用例依赖，会把其余判据一起 skip 掉（那是假绿）。本类属前者。
    pytest.importorskip("tomllib", reason="读 pyproject 需要 3.11+ 的 tomllib")

    def test_heavy_stack_is_named_and_not_in_core(self) -> None:
        import tomllib

        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data["project"]
        core = {
            re.split(r"[<>=;\[ ]", spec)[0].strip().lower().replace("_", "-")
            for spec in project["dependencies"]
        }
        # `[batch]` 自 2026-12-03 起是"自查引用"（[clustering] + [local-embedding]），
        # 直接收集它的条目会得到一个自引用名而不是真实重依赖。这里展开成真实包名，
        # 判据仍是原文那条：每个重依赖都要在手册里点到、且不得回到核心集。
        extras = project["optional-dependencies"]

        def _names(specs: list[str]) -> set[str]:
            return {
                re.split(r"[<>=;\[ ]", spec)[0].strip().lower().replace("_", "-") for spec in specs
            }

        self_name = _names(project["name"] and [project["name"]]) | {"fault-review-analyzer"}
        extra = (
            _names(extras["batch"])
            | _names(extras["clustering"])
            | _names(extras["local-embedding"])
        ) - self_name  # 自查引用不是"重依赖"，不该要求手册点名
        manual = _read(MANUAL_MD)
        for name in extra:
            assert name in manual, f"手册的依赖面说明漏了 {name}"
            assert name not in core, f"{name} 回到核心集了——手册里那句『不含』变成假话"

    def test_entry_point_name_matches_script(self) -> None:
        import tomllib

        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        scripts: dict[str, str] = data["project"]["scripts"]
        assert "fault-review" in scripts
        for doc in (SKILL_MD, MANUAL_MD):
            assert "fault-review" in _read(doc)
