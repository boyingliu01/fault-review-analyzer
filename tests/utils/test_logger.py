"""`src/utils/logger.py` 的契约测试（#12）。

三层，每层锁一类**实测会失效**的东西：

1. **contextvar 语义**：绑定 / 继承 / 异常还原 / asyncio 任务隔离。错了就是链路串不起来，
   或者并发作业互相串台。
2. **输出形态真的落得了地**：console 行里 grep 得到 correlation_id、json 行能被
   ``json.loads`` 且异常带完整 traceback。旧测试只断言"调用不抛异常"，所以
   "JSON 形态写了三年从未生效"这件事一直没人发现（#12 取证的首要事实）。
3. **配置面 ↔ 装配的闭环**：`AppConfig.logging.format` 的取值集合必须就是 `setup_logging()`
   的取值集合——M5-3 的口径是"能配就必须被读"。
"""

import ast
import asyncio
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from loguru import logger
from pydantic import ValidationError

from src.config.manager import ConfigManager
from src.config.models import LoggingConfig
from src.utils.logger import (
    CONSOLE,
    JSON,
    NO_CONTEXT,
    current_correlation_id,
    new_correlation_id,
    setup_logging,
    use_correlation_id,
    use_log_fields,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_to_current_stderr(message: Any) -> None:
    """把日志写到**写入时**的 `sys.stderr`（loguru 的 Message 是 str 子类）。

    pytest 每个用例换一对捕获流：直接把 handler 绑在 `sys.stderr` 上，等于绑死在本用例结束后
    就被关闭的那个缓冲区，后续用例一打日志就撞在已关闭流上。
    """
    sys.stderr.write(message)


@pytest.fixture
def restore_loguru():
    """用例结束后还原 loguru 的进程级全局态。

    `setup_logging()` 会 `logger.remove()` 掉**全部** handler；不还原就会把同一进程里后续
    用例的输出改掉（顺序依赖的来源）。patcher 不动：它是 import 时装的，本模块不负责拆。
    """
    yield
    logger.remove()
    logger.add(_write_to_current_stderr, level="DEBUG")


@pytest.fixture
def recorded_logs():
    """抓 (message, extra) 列表——读 patcher 的**实际产出**，不去碰 contextvar 内部结构。"""
    records: list[tuple[str, dict[str, Any]]] = []

    def sink(message: Any) -> None:
        records.append((str(message.record["message"]), dict(message.record["extra"])))

    sink_id = logger.add(sink, level="DEBUG", format="{message}")
    yield records
    logger.remove(sink_id)


def _json_lines(text: str) -> list[dict[str, Any]]:
    """把 sink 输出按"每行一条 JSON"解析；顺带锁住"一条记录一行"这个采集前提。"""
    return [json.loads(line) for line in text.strip().splitlines() if line.strip()]


class TestCorrelationIdContext:
    """contextvar 的绑定/继承/还原语义。"""

    def test_unbound_context_has_no_id(self) -> None:
        assert current_correlation_id() is None

    def test_generated_id_is_short_hex_and_unique(self) -> None:
        ids = {new_correlation_id() for _ in range(200)}
        assert len(ids) == 200
        for cid in ids:
            assert len(cid) == 12
            assert int(cid, 16) >= 0  # 十六进制：日志里要能整段 grep

    def test_bound_inside_block_and_cleared_after(self) -> None:
        with use_correlation_id() as cid:
            assert current_correlation_id() == cid
        assert current_correlation_id() is None

    def test_outer_id_is_inherited_not_replaced(self) -> None:
        """内层自造 id 会把一次批量执行切成 N 段——AC#3 要求的是"串得起来"。"""
        with use_correlation_id() as outer:
            with use_correlation_id() as inner:
                assert inner == outer
            assert current_correlation_id() == outer

    def test_explicit_id_wins_and_previous_is_restored(self) -> None:
        with use_correlation_id("aaaaaaaaaaaa") as outer:
            with use_correlation_id("bbbbbbbbbbbb") as inner:
                assert inner == "bbbbbbbbbbbb"
                assert current_correlation_id() == "bbbbbbbbbbbb"
            assert current_correlation_id() == outer

    def test_binding_is_restored_when_body_raises(self) -> None:
        with pytest.raises(RuntimeError, match="boom"), use_correlation_id("leak-check"):
            raise RuntimeError("boom")
        assert current_correlation_id() is None

    def test_concurrent_asyncio_tasks_do_not_cross_pollute(self) -> None:
        """asyncio 建任务时复制上下文：并发 worker 各绑各的 id，谁也不该看到别人的。"""

        async def observe() -> str | None:
            with use_correlation_id():
                await asyncio.sleep(0)  # 让出控制权，逼出串台
                return current_correlation_id()
            return None

        async def run_all() -> list[str | None]:
            return await asyncio.gather(*(observe() for _ in range(5)))

        seen = asyncio.run(run_all())
        assert all(item is not None for item in seen)
        assert len(set(seen)) == 5  # type: ignore[arg-type]


class TestFieldRouting:
    """上下文字段 → ``record["extra"]`` 的注入与优先级。"""

    def test_context_fields_reach_extra(self, recorded_logs: list) -> None:
        with use_log_fields(task_id="9000001"), use_correlation_id() as cid:
            logger.info("with context")
        assert recorded_logs == [("with context", {"task_id": "9000001", "correlation_id": cid})]

    def test_unbound_correlation_id_falls_back_to_placeholder(self, recorded_logs: list) -> None:
        """console 格式引用 `{extra[correlation_id]}`，缺字段会让整条日志渲染失败。"""
        logger.info("bare")
        assert recorded_logs[0][1]["correlation_id"] == NO_CONTEXT

    def test_explicit_kwargs_beat_context(self, recorded_logs: list) -> None:
        with use_correlation_id("aaaaaaaaaaaa"):
            logger.info("explicit kwargs", correlation_id="bbbbbbbbbbbb")
        assert recorded_logs[0][1]["correlation_id"] == "bbbbbbbbbbbb"

    def test_bound_fields_beat_context(self, recorded_logs: list) -> None:
        with use_log_fields(phase="outer"):
            logger.bind(phase="explicit").info("bound wins")
        assert recorded_logs[0][1]["phase"] == "explicit"

    def test_patcher_is_global_not_module_local(self, recorded_logs: list) -> None:
        """调用点在本模块（与 patcher 的宿主不同模块）也能拿到字段——"换模块零侵入"的直接证据。

        生产代码侧的同类锁在 `tests/analyzer/test_pipeline_refactored.py`（pipeline 自己的
        日志行）与 `tests/api/test_job_runner.py`（job worker 的日志行）。
        """
        with use_correlation_id("cccccccccccc"):
            logger.info("from another module")
        assert recorded_logs[0][1]["correlation_id"] == "cccccccccccc"


class TestConsoleRendering:
    """DEV 形态：彩色单行、含 correlation_id 列。"""

    def test_line_carries_the_correlation_id_column(self, restore_loguru: None, capsys) -> None:
        setup_logging(level="DEBUG")
        with use_correlation_id() as cid:
            logger.info("console payload")
        err = capsys.readouterr().err
        assert cid in err
        assert "console payload" in err

    def test_unbound_run_still_renders(self, restore_loguru: None, capsys) -> None:
        setup_logging(level="DEBUG")
        logger.info("no context at all")
        err = capsys.readouterr().err
        assert "no context at all" in err
        assert "Logging error" not in err


class TestJsonRendering:
    """PROD 形态：每行一条 JSON、字段齐全、异常不丢栈。"""

    def test_line_is_machine_readable_and_carries_fields(
        self, restore_loguru: None, capsys
    ) -> None:
        setup_logging(level="INFO", log_format=JSON)
        with use_log_fields(task_id="9000002"), use_correlation_id() as cid:
            logger.info("json payload")
        records = _json_lines(capsys.readouterr().err)
        assert len(records) == 1
        extra = records[0]["record"]["extra"]
        assert extra["correlation_id"] == cid
        assert extra["task_id"] == "9000002"
        assert records[0]["record"]["message"] == "json payload"

    def test_exception_keeps_the_full_traceback(self, restore_loguru: None, capsys) -> None:
        """旧自带序列化器输出 `str(exception)`（丢栈）；换 loguru 原生 serialize 后必须留栈。

        #31 记的是另一件事（`run_single` 兜底故意不打异常本体），不是这里。
        """
        setup_logging(level="INFO", log_format=JSON)
        try:
            raise ValueError("deep-cause-sentinel")
        except ValueError:
            logger.exception("analysis blew up")
        records = _json_lines(capsys.readouterr().err)
        # serialize 把异常拆两处：`record.exception` 给类型/消息（可聚合），完整栈在 `text`
        # 尾部（人可读）。两侧都要在——只有 `str(exception)` 就是旧序列化器丢栈的形态。
        assert records[0]["record"]["exception"]["type"] == "ValueError"
        assert records[0]["record"]["exception"]["value"] == "deep-cause-sentinel"
        assert "Traceback (most recent call last)" in records[0]["text"]
        assert "ValueError: deep-cause-sentinel" in records[0]["text"]

    def test_file_sink_writes_one_json_per_line(self, restore_loguru: None, tmp_path: Path) -> None:
        """父目录不存在也必须能写：`.env.example` 文档化的 `./logs/app.log` 靠这个行为。"""
        log_file = tmp_path / "nested" / "deeper" / "app.log"
        setup_logging(level="INFO", log_format=JSON, log_file=str(log_file))
        with use_correlation_id("dddddddddddd") as cid:
            logger.info("first")
            logger.warning("second")
        lines = log_file.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2
        assert all(json.loads(line)["record"]["extra"]["correlation_id"] == cid for line in lines)


class TestSetupLoggingContract:
    """装配函数自身的行为。"""

    def test_unknown_format_raises_instead_of_silently_falling_back(self) -> None:
        with pytest.raises(ValueError, match="log_format"):
            setup_logging(log_format="text")

    def test_repeated_calls_do_not_stack_handlers(self, restore_loguru: None, capsys) -> None:
        """两个进程入口 + 测试都会调它；不 remove 先行就是每条日志打印 N 遍。"""
        setup_logging(level="INFO")
        setup_logging(level="INFO")
        logger.info("once")
        assert len(capsys.readouterr().err.strip().splitlines()) == 1

    def test_level_threshold_is_applied(self, restore_loguru: None, capsys) -> None:
        setup_logging(level="WARNING")
        logger.info("hidden")
        logger.warning("visible")
        err = capsys.readouterr().err
        assert "hidden" not in err
        assert "visible" in err

    @pytest.mark.parametrize("log_format", [CONSOLE, JSON])
    def test_both_documented_forms_render_a_line(
        self, restore_loguru: None, capsys, log_format: str
    ) -> None:
        setup_logging(level="INFO", log_format=log_format)
        logger.info("smoke")
        assert "smoke" in capsys.readouterr().err

    def test_sink_survives_the_stream_it_was_configured_under(
        self,
        restore_loguru: None,
        capsys,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """装配之后把当时的 stderr 关掉，日志仍要写得出去（#12 接线引入、#14 全量回归抓回）。

        `logger.add(sys.stderr, ...)` 绑的是**装配那一刻**的流对象。谁在此之后换掉或关掉
        `sys.stderr`——重定向日志的库用户、每用例换一对捕获流的 pytest——这个 handler 就废了：
        每条日志撞在已关闭流上，loguru 把整段「Logging error + Traceback」打进**当时的** stderr。
        实测形状是 CLI fail-closed 清单后面挂一坨 traceback（`load_config_or_exit` 在校验失败
        时还没走到装配，于是用的是别人留下的死 handler）。
        """
        stale = io.StringIO()
        monkeypatch.setattr(sys, "stderr", stale)
        setup_logging(level="INFO")  # 此刻 sink 拿到的就是 stale
        stale.close()
        monkeypatch.undo()  # sys.stderr 回到本用例的捕获流；stale 已死
        logger.info("logged after the configured stream died")
        err = capsys.readouterr().err
        assert "logged after the configured stream died" in err
        assert "Logging error" not in err
        assert "I/O operation on closed file" not in err


class TestConfigLayerMatchesAssembly:
    """`AppConfig.logging` ↔ `setup_logging()` 的取值集合必须同源。"""

    def test_default_form_is_console_for_both_layers(self) -> None:
        assert LoggingConfig().format == CONSOLE

    @pytest.mark.parametrize("log_format", [CONSOLE, JSON])
    def test_every_assembly_form_is_accepted_by_config_layer(
        self, restore_loguru: None, log_format: str
    ) -> None:
        """反向漂移（配置允许 json、装配不认）会让 CLI 带着合法配置直接崩在装配上。"""
        assert LoggingConfig(format=log_format).format == log_format
        setup_logging(log_format=log_format)

    def test_raw_loguru_format_string_is_no_longer_a_valid_value(self) -> None:
        """旧默认值就是这么一串裸格式串，而且零读者——留着等于摆一个改了不生效的旋钮。"""
        with pytest.raises(ValidationError, match="format must be one of"):
            LoggingConfig(format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | {message}")

    def test_env_overrides_reach_the_config_object(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "WARNING")
        monkeypatch.setenv("LOG_FORMAT", JSON)
        logging_cfg = ConfigManager().load(validate=False).logging
        assert (logging_cfg.level, logging_cfg.format) == ("WARNING", JSON)

    def test_section_read_and_whole_tree_read_agree(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`load_logging_config()` 只是**少构造整棵树**，不是第二套取值口径。

        API 入口取段、CLI 取整棵（它本来就跑完整校验），两条读法若漂开，同一份
        config.yaml 就会在两处给出不同的日志形态——那正是 #12 要消灭的"两种答案"。
        """
        monkeypatch.setenv("LOG_LEVEL", "WARNING")
        monkeypatch.setenv("LOG_FORMAT", JSON)
        assert ConfigManager().load_logging_config() == ConfigManager().load(validate=False).logging

    def test_section_read_tolerates_dirty_values_in_other_sections(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """与日志无关的脏值不得拦住日志装配：服务面的配置校验口径属 #27。"""
        monkeypatch.setenv("LLM_TEMPERATURE", "not-a-number")
        assert ConfigManager().load_logging_config().format == CONSOLE

    def test_section_read_still_rejects_a_bad_log_format(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """放宽到"只管本段"不等于不校验：`LOG_FORMAT` 拼错必须当场拦住。"""
        monkeypatch.setenv("LOG_FORMAT", "yaml")
        with pytest.raises(ValidationError, match="format must be one of"):
            ConfigManager().load_logging_config()

    def test_env_to_assembly_end_to_end(
        self,
        restore_loguru: None,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys,
    ) -> None:
        """AC#1 + AC#4 的闭环：env → AppConfig → setup_logging → 真按 PROD JSON 形态出字。

        两侧 sink 都要验：只验文件会漏掉"config 里写 json、stderr 仍打彩色行"这种半接线。
        """
        monkeypatch.setenv("LOG_FORMAT", JSON)
        monkeypatch.setenv("LOG_FILE", str(tmp_path / "app.log"))
        logging_cfg = ConfigManager().load(validate=False).logging
        setup_logging(
            level=logging_cfg.level,
            log_format=logging_cfg.format,
            log_file=logging_cfg.file,
        )
        with use_correlation_id() as cid:
            logger.info("assembled from config")
        stderr_records = _json_lines(capsys.readouterr().err)
        assert [r["record"]["extra"]["correlation_id"] for r in stderr_records] == [cid]
        written = (tmp_path / "app.log").read_text(encoding="utf-8").strip().splitlines()
        assert json.loads(written[0])["record"]["message"] == "assembled from config"


class TestSingleAssemblyPoint:
    """判据 1 的防复发锁：全仓只允许一个日志装配实现、两个装配调用点。

    #12 的根因就是"能力有、接法散"：`server.py` 自带一套旁路读 env 的装配，`utils` 里另有
    `setup_logger`，两边口径互不相干。散点回归不会被 review 拦住，只会被测试拦住。

    一律走 AST 而不是文本匹配：`logger.py` 与 `models.py` 的 **文档字符串** 里本来就要写
    `setup_logger` / `setup_logging()` 这些名字来说明取舍，按文本扫会把"解释为什么删"判成
    "有人又用了一遍"。（这正是 #9 门禁里 `# noqa` 误报的同一类坑。）
    """

    #: 允许调用 `setup_logging()` 的进程入口（装配点必须显式列举，多一个就要在此说明理由）
    #: 路径一律用正斜杠的 posix 形态，与 `_files_calling` 产出的形态同源。
    #: 此前这里写死反斜杠、那边用 `str(relative_to(...))`（平台形态），于是 Windows
    #: 两侧都是 `src\api\server.py` 恒绿，Linux（CI 的 test matrix）实际侧变成
    #: `src/api/server.py` → 两个用例在 3.10/3.12 三个 job 同时红（2026-09-18 实测）。
    #: 判据不该随执行平台变，故统一 as_posix()。
    _ASSEMBLY_ENTRYPOINTS: frozenset[str] = frozenset(
        {"src/api/server.py", "src/cli/config_entry.py"}
    )
    #: loguru 全局态（handler / core 配置）只准在本模块内触碰
    _HANDLER_OWNER: str = "src/utils/logger.py"
    _HANDLER_METHODS: frozenset[str] = frozenset({"add", "remove", "configure"})
    _REMOVED_SHIMS: frozenset[str] = frozenset(
        {"setup_logger", "get_logger", "StructuredLogger", "get_correlation_id"}
    )

    @staticmethod
    def _production_files() -> list[Path]:
        """入库的生产面：`src/` 全部 + `scripts/` 全部（不含 gitignored 草稿区）。

        `scripts/temp/` 是 `.gitignore` 排除的一次性验证草稿（40+ 个历史文件），既不入库、
        也不被任何门禁 lint，把它算成"装配点"是在给草稿区立规矩而不是给生产立规矩。
        """
        roots = [REPO_ROOT / "src", REPO_ROOT / "scripts"]
        files: list[Path] = []
        for root in roots:
            for path in root.rglob("*.py"):
                relative = path.relative_to(REPO_ROOT)
                if relative.parts[:2] == ("scripts", "temp") or "__pycache__" in relative.parts:
                    continue
                files.append(path)
        return sorted(files)

    @staticmethod
    def _field_owner(node: ast.AST) -> ast.Name | None:
        """`obj.attr` 里的 `obj`，前提它是裸名；其余形态返回 None（不计入判据）。"""
        if not isinstance(node, ast.Attribute):
            return None
        receiver = node.value
        return receiver if isinstance(receiver, ast.Name) else None

    @classmethod
    def _called_name(cls, node: ast.AST) -> str | None:
        """把一次调用还原成"被调用的名字"（`foo` 或 `logger.remove`）。

        单独抽出来是因为"一个调用表达式该算成哪个名字"有两套规则（裸名 / 绑定到 logger 的
        属性），把它们和"扫全树找命中"的循环揉在一起就没人看得懂判据到底是什么。
        """
        if not isinstance(node, ast.Call):
            return None
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        receiver = cls._field_owner(func)
        if receiver is None:
            return None
        # `logger.remove()` 这类属性调用：要求接收者是 loguru 的 logger，避免把
        # 任意对象的 .add()（如 set.add、list.append 语义的自定义容器）也算进来
        return f"{receiver.id}.{func.attr}" if receiver.id == "logger" else None

    @classmethod
    def _calls_any(cls, tree: ast.AST, names: frozenset[str] | set[str]) -> bool:
        """该语法树里是否出现过对 `names` 的调用（命中即停）。"""
        for node in ast.walk(tree):
            called = cls._called_name(node)
            if called is not None and called in names:
                return True
        return False

    @classmethod
    def _files_calling(cls, names: frozenset[str] | set[str]) -> set[str]:
        """返回"调用了这些名字之一"的生产文件（相对路径）集合。"""
        return {
            path.relative_to(REPO_ROOT).as_posix()
            for path in cls._production_files()
            if cls._calls_any(ast.parse(path.read_text(encoding="utf-8")), names)
        }

    def test_only_logger_module_touches_loguru_handlers(self) -> None:
        names = {f"logger.{method}" for method in self._HANDLER_METHODS}
        assert self._files_calling(names) == {self._HANDLER_OWNER}

    def test_only_the_two_process_entrypoints_assemble_logging(self) -> None:
        assert self._files_calling({"setup_logging"}) == self._ASSEMBLY_ENTRYPOINTS

    @staticmethod
    def _symbol_name(node: ast.AST) -> str | None:
        """把 AST 节点还原成"代码里用到的符号名"，非符号节点返回 None。

        只取名字、不看文档字符串/注释：历史名字出现在解释"为什么删"的文字里是应该的，
        不能算成复活。这条判据此前埋在两层循环里，抽出来才看得见它到底取了哪几类节点。
        """
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.alias)):
            return node.name
        return None

    @classmethod
    def _used_symbols(cls, tree: ast.AST) -> set[str]:
        """该语法树里出现过的全部符号名。"""
        names = (cls._symbol_name(node) for node in ast.walk(tree))
        return {name for name in names if name is not None}

    def test_removed_shims_do_not_come_back(self) -> None:
        """`setup_logger` / `get_logger` / `StructuredLogger` / `get_correlation_id` 已删；
        复活任意一个就是回到"同一职责两种答案"。"""
        hits = {
            path.relative_to(REPO_ROOT).as_posix()
            for path in self._production_files()
            if self._used_symbols(ast.parse(path.read_text(encoding="utf-8"))) & self._REMOVED_SHIMS
        }
        assert hits == set()
