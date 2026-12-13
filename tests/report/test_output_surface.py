"""批次4 输出面契约：四格式同源、模板单一事实源、HTML 转义、PDF 不撒谎。

覆盖此前实测到的五类缺口：
1. generate_single 的 JSON 分支只 dump 五个键，调用方传入的 violations /
   code_change_analysis / standard_matches / conclusion_review 被静默丢弃；
2. HTML 分支不渲染 improvements / delphi_review，且 Template(...) 不转义，
   故障单标题等外部文本按 HTML 注入；
3. 包内 templates/*.j2 从没被加载（只有显式传 template_dir 才建 Environment），
   与内联常量早已漂移——改文件不影响任何输出；
4. CLI report 的 --format 收下不用、文件名硬编码 .md；缓存只有原始工单时照样
   打印"报告已生成"；
5. ReportFormat.PDF 返回 HTML 内容、落盘叫 .pdf。
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from src.cache.manager import CacheManager
from src.cli.main import app
from src.report.generator import (
    BATCH_TEMPLATE,
    CLUSTER_TEMPLATE,
    DEFAULT_HTML_TEMPLATE,
    DEFAULT_TEMPLATE,
    ReportData,
    ReportFormat,
    ReportGenerator,
    ReportType,
    build_single_report_payload,
    parse_report_format,
)
from src.report.models import BatchReport, ClusterReport

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "src" / "report" / "templates"

# 单故障报告的完整载荷键：新增字段必须同时进四种格式，判据在这里加一条
SINGLE_PAYLOAD_KEYS = {
    "task_data",
    "task_id",
    "title",
    "summary",
    "segments",
    "labels",
    "root_causes",
    # #64 现象 A：类别分组形状（模板按它渲染，标题集合因此无重复）
    "root_cause_groups",
    # 深度根因（5 层追问）：并入「根因分析」段渲染，不单开章节。
    "deep_root_causes",
    # 图表数据（ROADMAP §9.1）：分组计数的纯数据面，JSON 与 Excel 同源。
    "charts",
    "suggestions",
    "improvements",
    "violations",
    "code_change_analysis",
    "standard_matches",
    # #64 现象 B：空条款的成因与说明（模式为 None 时整节不渲染）
    "standards_match_mode",
    "standards_section_visible",
    "standards_match_note",
    "conclusion_review",
    "delphi_review",
    # #32/#49：证据缺口清单（本次是在缺哪类证据的情况下得出结论）——四种格式同源。
    "degradations",
    # #26 REQ-3：六阶段执行状态元信息（机器可判；空 dict = 老缓存）——四种格式同源。
    "stage_status",
    # #51：数据库脚本证据（解析事实 + 回退留痕；脱敏边界见 R-6）——四种格式同源。
    "sql_change_summary",
    "sql_probe_chain",
    # #82：章节导航（只列本节确实会渲染的锚点）——四种格式同源。
    "toc",
    "metadata",
}

FULL_KWARGS: dict[str, object] = {
    "segments": [{"type": "开发阶段", "content": "改了配置未回归"}],
    "labels": [{"name": "配置变更", "category": "change", "confidence": 0.9}],
    "root_causes": [
        {
            "cause_type": "流程执行缺失",
            "description": "上线未做回归",
            "evidence": ["时间线缺回归记录"],
            "confidence": 0.8,
        }
    ],
    "suggestions": ["兜底建议"],
    "improvements": [
        {
            "root_cause": "流程执行缺失",
            "measure": "上线卡点强制回归清单",
            "acceptance_criteria": "卡点覆盖率100%",
            "expected_impact": "同类问题归零",
            "priority": "high",
            "category": "process",
            "rule_ids": ["R-001"],
        }
    ],
    "violations": [
        {
            "rule_id": "R-001",
            "rule_name": "变更未评审",
            "severity": "high",
            "message": "缺少评审记录",
        }
    ],
    "code_change_analysis": {
        "summary": {
            "total_commits": 2,
            "total_files_changed": 3,
            "authors": ["张三"],
            "modules": ["api"],
        },
        "diff_stats": {"total_added": 120, "total_removed": 30},
        "detected_patterns": [{"type": "配置项修改"}],
        "analysis_text": "改动了超时配置",
    },
    "standard_matches": [
        {
            "rule_id": "R-002",
            "rule_title": "上线前回归",
            "relation": "violated",
            "level": "mandatory",
            "confidence": 0.85,
            "similarity": 0.72,
            "evidence": "无回归记录",
        }
    ],
    "conclusion_review": {
        "reviewed_at": "2026-09-01T10:00:00",
        "method": "delphi",
        "reviewers": ["A", "B"],
        "max_rounds": 3,
        "revoked": [
            {"cause_type": "误判根因", "description": "与代码无关", "conclusion_reason": "证据不足"}
        ],
    },
    "delphi_review": {
        "reviewed_at": "2026-09-01T11:00:00",
        "method": "delphi",
        "reviewers": ["A", "B"],
        "max_rounds": 3,
        "revoked": [
            {
                "rule_id": "R-003",
                "rule_name": "误报规则",
                "message": "实为既有逻辑",
                "delphi_verdict": "false_positive",
                "delphi_reason": "非本次变更引入",
            }
        ],
    },
}


def _task_data() -> dict[str, object]:
    return {"task_id": 900001, "title": "合成标题", "summary": "合成概要"}


@pytest.fixture(autouse=True)
def _frozen_generated_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """冻结报告时间戳：本文件比的是**模板**，不是时钟。

    `test_default_template_is_only_fallback` 断言"包内 .j2"与"内联兜底常量"渲染结果**全等**，
    而正文带着 `*报告生成时间: {{ metadata.generated_at }}*`（`generator.py:286`，值来自
    `_get_timestamp()` 的 `%Y-%m-%d %H:%M:%S`）。两次 `generate_single()` 之间只要跨过一秒边界
    就会不相等——这是提交门禁实跑抓到的一条概率性红（同一份代码，前后两轮一轮红一轮绿）。
    与 #14 快照基线同源的做法：冻源头，不洗输出。
    """

    def _frozen_timestamp() -> str:
        return "FROZEN-GENERATED-AT"

    monkeypatch.setattr(ReportGenerator, "_get_timestamp", staticmethod(_frozen_timestamp))


class TestSinglePayloadIsSingleSource:
    """四种格式共用一份载荷，任何格式都不可能再漏字段。"""

    # @test REQ-51-2 数据库模型变更证据（#51/#69）
    # @covers AC-51-2-1
    def test_payload_contains_every_field(self) -> None:
        payload = build_single_report_payload(_task_data(), **FULL_KWARGS)  # type: ignore[arg-type]
        assert set(payload) == SINGLE_PAYLOAD_KEYS

    def test_json_carries_all_analysis_fields(self) -> None:
        """JSON 分支曾只 dump 五个键——这里逐个验证被带全。"""
        generator = ReportGenerator()
        raw = generator.generate_single(
            _task_data(),
            format=ReportFormat.JSON,
            **FULL_KWARGS,  # type: ignore[arg-type]
        )
        data = json.loads(raw)
        assert set(data) == SINGLE_PAYLOAD_KEYS
        assert data["violations"][0]["rule_name"] == "变更未评审"
        assert data["standard_matches"][0]["rule_id"] == "R-002"
        assert data["code_change_analysis"]["diff_stats"]["total_added"] == 120
        assert data["conclusion_review"]["revoked"][0]["cause_type"] == "误判根因"
        assert data["delphi_review"]["revoked"][0]["rule_id"] == "R-003"
        assert data["improvements"][0]["measure"] == "上线卡点强制回归清单"

    def test_json_serializes_datetime_via_default_str(self) -> None:
        """中间结果带非原生可序列化对象时，报告面不该整体失败。"""
        kwargs = {**FULL_KWARGS, "code_change_analysis": {"generated": datetime(2026, 9, 1)}}
        raw = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.JSON,
            **kwargs,  # type: ignore[arg-type]
        )
        assert "2026-09-01" in json.loads(raw)["code_change_analysis"]["generated"]


class TestRootCauseEvidenceShape:
    """根因证据形状归一（#14 建快照基线时发现的渲染缺陷）。

    `RootCause.evidence` 注解是 `list[str]`，但 dataclass 不校验运行时形状：LLM 输出一整段
    字符串时，模板的 `{% for ev in cause.evidence %}` 会**逐字符**成条。归一化放在
    `build_single_report_payload`（四种格式的唯一载荷出口），因此这里既锁形状也锁"不越界"：
    违规项证据自有模板处理（`violation_detector` 有意 join 成整段），不在归一范围内。
    """

    @staticmethod
    def _evidence_of(root_cause: dict[str, Any]) -> list[str]:
        payload = build_single_report_payload(_task_data(), root_causes=[root_cause])
        evidence: list[str] = payload["root_causes"][0]["evidence"]
        return evidence

    def test_string_evidence_becomes_one_line_per_row(self) -> None:
        assert self._evidence_of({"evidence": "第 42 行未判空"}) == ["第 42 行未判空"]
        assert self._evidence_of({"evidence": "第一行\n第二行"}) == ["第一行", "第二行"]

    def test_list_evidence_keeps_order_and_drops_blanks(self) -> None:
        assert self._evidence_of({"evidence": ["b", "  ", "a"]}) == ["b", "a"]

    def test_none_evidence_becomes_empty_list(self) -> None:
        assert self._evidence_of({"evidence": None}) == []

    def test_normalization_does_not_mutate_caller_dicts(self) -> None:
        """载荷构造不能改写调用方的对象：pipeline 之后还要用同一份 root_causes 生成改进措施。"""
        root_cause: dict[str, Any] = {
            "cause_type": "代码缺陷",
            "description": "未判空",
            "evidence": "整段字符串",
        }

        build_single_report_payload(_task_data(), root_causes=[root_cause])

        assert root_cause["evidence"] == "整段字符串"

    def test_violation_evidence_is_left_untouched(self) -> None:
        """越界即双份口径：违规证据的形状由 violation_detector 决定，模板已兼容两种。"""
        violations = [{"rule_id": "R-001", "evidence": "a\nb"}]
        payload = build_single_report_payload(_task_data(), violations=violations)
        assert payload["violations"][0]["evidence"] == "a\nb"


class TestSingleHtmlAndMarkdownSurface:
    """HTML 全段渲染 + 转义；Markdown 不转义。"""

    def test_html_renders_all_sections(self) -> None:
        html = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.HTML,
            **FULL_KWARGS,  # type: ignore[arg-type]
        )
        for heading in (
            "故障详情",
            "代码变更分析",
            "规范违规检测",
            "规范匹配",
            "分类标签",
            "根因分析",
            "结论域复审",
            "违规复审审计（Delphi）",
            "改进建议与行动项",
        ):
            assert heading in html, f"HTML 缺章节: {heading}"
        # 真实行动项压掉填充句（improvements 存在时不再输出兜底 suggestions）
        assert "上线卡点强制回归清单" in html
        assert "兜底建议" not in html
        assert "R-003" in html

    def test_html_escapes_untrusted_ticket_text(self) -> None:
        """故障单标题是不可信外部输入，不能当 HTML 注入。"""
        task = {"task_id": 1, "title": "<script>alert('x')</script>", "summary": "A & B"}
        html = ReportGenerator().generate_single(task, format=ReportFormat.HTML)
        assert "<script>alert" not in html
        assert "&lt;script&gt;" in html
        assert "A &amp; B" in html

    def test_html_renders_stage_status_badges(self) -> None:
        """阶段状态徽标（#26 REQ-3）：有状态时章节头渲染对应徽标；无状态时不渲染。

        轻量断言（技术评审 R3 minor）：锁徽标类名与值出现即可，不锁整段布局。
        """
        html = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.HTML,
            stage_status={"fetch": "success", "code_change": "degraded", "rules": "failed"},
            **FULL_KWARGS,  # type: ignore[arg-type]
        )
        assert "badge badge-success" in html and ">成功</span>" in html
        assert "badge badge-degraded" in html and ">降级</span>" in html
        assert "badge badge-failed" in html and ">失败</span>" in html
        assert ">无素材</span>" not in html, "未出现的取值不得渲染（CSS 类定义不算）"

        bare = ReportGenerator().generate_single(_task_data(), format=ReportFormat.HTML)
        assert '<span class="badge' not in bare, "stage_status 为空（老缓存）时不得渲染任何徽标"

    def test_markdown_does_not_escape(self) -> None:
        """Markdown 里 & < 必须原样出，被 HTML 转义就毁了报告可读性。"""
        task = {"task_id": 1, "title": "A & B <1>", "summary": ""}
        md = ReportGenerator().generate_single(task, format=ReportFormat.MARKDOWN)
        assert "A & B <1>" in md
        assert "&amp;" not in md

    def test_markdown_renders_improvements_and_delphi(self) -> None:
        md = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.MARKDOWN,
            **FULL_KWARGS,  # type: ignore[arg-type]
        )
        assert "## 改进建议与行动项" in md
        assert "验收标准: 卡点覆盖率100%" in md
        assert "关联规范: R-001" in md
        assert "## 违规复审审计（Delphi）" in md
        assert "误报规则" in md


class TestSqlEvidenceSection:
    """#51 R-5 第 12 项：payload 带 sql_change_summary 时报告必须出现
    「数据库脚本证据」节（禁止"有键不渲染"的静默漂移）；summary 缺席
    （老缓存/未取到）时整节不出现。"""

    SQL_EVIDENCE_KWARGS: dict[str, object] = {
        "sql_change_summary": {
            "category_counts": {"add_column": 2, "modify_column": 1},
            "tables": ["t_order"],
            "columns": ["status"],
            "rollback_count": 1,
            "statement_count": 3,
        },
        "sql_probe_chain": [
            {"level": "fault", "request": "900001", "outcome": "hit", "detail": "2 条脚本"},
            {"level": "introduce", "request": "", "outcome": "skipped", "detail": ""},
        ],
    }

    def test_markdown_renders_sql_evidence_section(self) -> None:
        md = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.MARKDOWN,
            **self.SQL_EVIDENCE_KWARGS,  # type: ignore[arg-type]
        )
        assert "## 数据库脚本证据" in md
        assert "add_column" in md and "modify_column" in md
        assert "涉及表: t_order" in md
        assert "涉及列: status" in md
        assert "回滚脚本数: 1" in md and "语句总数: 3" in md
        assert "取数回退链" in md and "hit" in md and "skipped" in md

    def test_html_renders_sql_evidence_section(self) -> None:
        html = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.HTML,
            **self.SQL_EVIDENCE_KWARGS,  # type: ignore[arg-type]
        )
        assert "数据库脚本证据" in html
        assert "涉及表: t_order" in html
        assert "取数回退链" in html
        assert "t_order" in html

    def test_html_renders_sql_evidence_stage_badge(self) -> None:
        """sql_evidence 徽标：判定参照 test_html_renders_stage_status_badges——
        CSS 类定义不算渲染，徽标文本必须真实出现。"""
        html = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.HTML,
            stage_status={"sql_evidence": "degraded"},
            **self.SQL_EVIDENCE_KWARGS,  # type: ignore[arg-type]
        )
        assert "badge badge-degraded" in html and ">降级</span>" in html

        bare = ReportGenerator().generate_single(_task_data(), format=ReportFormat.HTML)
        assert "数据库脚本证据" not in bare, "summary 为 None（老缓存）时整节不出现"


class TestCacheRenderFieldList:
    """缓存 → 渲染的字段清单必须覆盖载荷入参（漏一个键不报错，只让章节静默消失）。"""

    def test_cache_field_list_covers_every_payload_input(self) -> None:
        import inspect

        from src.cli.commands.report import _ANALYSIS_FIELDS

        payload_params = set(inspect.signature(build_single_report_payload).parameters)
        # task_data/generated_at 由调用点给；suggestions 与 degradations 不经缓存
        # （前者由 ReportHandler 现推，后者是本次执行事实，缓存里没有）。
        # `charts` 也是现算派生的：它由 `_excel_charts(analysis)` 从 root_causes /
        # standard_matches / improvements **算出来**，不是独立存储的一份数据。
        # 放进缓存会造成"缓存里一份、现算一份"的双写漂移——正是本测试要防的形态。
        not_cacheable = {"task_data", "generated_at", "suggestions", "degradations", "charts"}
        missing = (payload_params - not_cacheable) - set(_ANALYSIS_FIELDS)
        assert not missing, f"缓存重渲染会丢掉这些字段: {sorted(missing)}"


class TestTemplateSourceContract:
    """包内 .j2 是默认真实路径，且与内联常量逐字节一致（单一事实源）。"""

    @pytest.mark.parametrize(
        ("filename", "constant"),
        [
            ("single.md.j2", DEFAULT_TEMPLATE),
            ("cluster.md.j2", CLUSTER_TEMPLATE),
            ("batch.md.j2", BATCH_TEMPLATE),
            ("single.html.j2", DEFAULT_HTML_TEMPLATE),
        ],
    )
    def test_file_equals_constant(self, filename: str, constant: str) -> None:
        on_disk = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
        assert on_disk == constant, f"{filename} 与内联常量漂移，渲染结果会随加载来源变化"

    def test_default_generator_loads_package_templates(self) -> None:
        """此前只有显式传 template_dir 才建 Environment，包内模板形同虚设。"""
        generator = ReportGenerator()
        assert generator._env is not None
        assert generator.templates_dir == TEMPLATES_DIR

    def test_default_template_is_only_fallback(self) -> None:
        """删掉文件模板后仍出报告（内联兜底），且与正常渲染一致。"""
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_dir = Path(tmpdir)
            file_based = ReportGenerator().generate_single(
                _task_data(),
                format=ReportFormat.MARKDOWN,
                **FULL_KWARGS,  # type: ignore[arg-type]
            )
            fallback = ReportGenerator(template_dir=empty_dir).generate_single(
                _task_data(),
                format=ReportFormat.MARKDOWN,
                **FULL_KWARGS,  # type: ignore[arg-type]
            )
        assert file_based == fallback


class TestFormatParsingAndExtension:
    def test_parse_accepts_case_and_spaces(self) -> None:
        assert parse_report_format("  HTML ") == ReportFormat.HTML

    def test_parse_rejects_unknown_with_choices(self) -> None:
        with pytest.raises(ValueError, match="不支持的报告格式"):
            parse_report_format("docx")

    def test_report_data_pdf_raises(self) -> None:
        """generate() 面的 PDF 同样不再返回 HTML。"""
        data = ReportData(
            title="t", type=ReportType.SUMMARY, generated_at=datetime(2026, 9, 1), summary={}
        )
        with pytest.raises(NotImplementedError):
            ReportGenerator()._generate_content(data, ReportFormat.PDF)


class TestClusterAndBatchSurface:
    def test_cluster_json_includes_tasks(self) -> None:
        cr = ClusterReport(
            cluster_id=2,
            task_count=2,
            labels=[],
            common_root_causes=[],
            summary="s",
            suggestions=[],
            tasks=[{"task_id": 900002, "title": "成员单"}],
        )
        payload = json.loads(ReportGenerator().generate_cluster(cr, format=ReportFormat.JSON))
        assert payload["tasks"][0]["task_id"] == 900002

    def test_batch_renders_overall_summary(self) -> None:
        """overall_summary 此前既不进 markdown 也不进 JSON。"""
        br = BatchReport(
            total_tasks=3,
            cluster_count=1,
            cluster_reports=[
                ClusterReport(
                    cluster_id=1,
                    task_count=3,
                    labels=[{"name": "配置类"}],
                    common_root_causes=[],
                    summary="成员概览",
                    suggestions=[],
                    tasks=[{"task_id": 900003, "title": "聚类成员"}],
                )
            ],
            overall_summary="聚类模式: text_only",
            recommendations=[],
        )
        generator = ReportGenerator()
        md = generator.generate_batch(br)
        assert "聚类模式: text_only" in md
        assert "900003" in md
        payload = json.loads(generator.generate_batch(br, format=ReportFormat.JSON))
        assert payload["overall_summary"] == "聚类模式: text_only"
        assert payload["cluster_reports"][0]["tasks"][0]["task_id"] == 900003


# ---------- CLI: --format 真生效 + 缓存空壳如实提示 ----------


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _write_cli_config(tmp_path: Path, db_path: Path) -> Path:
    """写一份指向临时缓存的最小 config.yaml（PUSH7b R2 Major：YAML 模板单点维护，
    cli_config 夹具与自建缓存的用例共用，不再各抄一份）。"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""api:
  base_url: "https://example.com"
  timeout: 30
  retry: 3
  api_key: ""
cache:
  db_path: "{str(db_path).replace(chr(92), "/")}"
  ttl: 3600
  enabled: true
output:
  directory: "{str(tmp_path / "output").replace(chr(92), "/")}"
""",
        encoding="utf-8",
    )
    return config_path


@pytest.fixture
def cli_config(tmp_path: Path) -> Path:
    """指向临时缓存的配置文件（report 走 validate=False，凭据留空也能跑）。

    故意塞两条：`900001` 只有原始工单（未 analyze），`900002` 已 analyze
    （原始工单走 save_task，分析产物走 save_analysis——#67 写侧接通后这就是
    pipeline 落库的真实形态，测试按它造夹具）。
    """
    db_path = tmp_path / "cache.db"
    with CacheManager(db_path=db_path, ttl=3600) as manager:
        manager.save_task(900001, {"task_id": 900001, "title": "只有原始工单", "description": "d"})
        manager.save_task(900002, {"task_id": 900002, "title": "已分析的单", "description": "d"})
        manager.save_analysis(
            900002,
            {
                "labels": [{"name": "编码环节", "category": "phase", "confidence": 0.9}],
                "root_causes": [
                    {
                        "cause_type": "数据完整性约束缺失",
                        "description": "缺少唯一约束校验",
                        "evidence": ["时间线缺校验记录"],
                        "confidence": 0.8,
                    }
                ],
            },
        )
    config_path = _write_cli_config(tmp_path, db_path)
    return config_path


class TestCliReportFormatOption:
    """--format 曾被收下就丢掉、文件名恒为 .md。"""

    @pytest.mark.parametrize("fmt,ext", [("markdown", "md"), ("html", "html"), ("json", "json")])
    def test_format_decides_suffix(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path, fmt: str, ext: str
    ) -> None:
        out_dir = tmp_path / "reports"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900002",  # 带分析产物那条：走正式名 + exit 0
                "--config",
                str(cli_config),
                "-o",
                str(out_dir),
                "-f",
                fmt,
            ],
        )
        assert result.exit_code == 0, result.output
        written = list(out_dir.glob(f"*.{ext}"))
        assert len(written) == 1, f"--format {fmt} 应产出 .{ext}: {result.output}"
        assert not list(out_dir.glob("*.md")) or ext == "md"

    def test_unknown_format_fails_at_entry(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900001",
                "--config",
                str(cli_config),
                "-o",
                str(tmp_path),
                "-f",
                "docx",
            ],
        )
        assert result.exit_code == 2
        assert "不支持的报告格式" in result.output

    def test_pdf_rejected_with_alternative(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900001",
                "--config",
                str(cli_config),
                "-o",
                str(tmp_path),
                "-f",
                "pdf",
            ],
        )
        assert result.exit_code == 2
        assert "html" in result.output

    def test_cache_without_analysis_says_so(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        """缓存只存原始工单时不能再假装"报告已生成"却毫无分析内容。"""
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900001",
                "--config",
                str(cli_config),
                "-o",
                str(tmp_path / "out"),
            ],
        )
        assert "无分析产物" in result.output


class TestCliNoAnalysisMustNotClobber:
    """#67 止血：`report generate` 无分析产物时不得占用 `analyze` 的产物文件名。

    实测的破坏形态（真单号，2026-10-08）：`analyze single <TID> -o DIR` 落盘 5392 字节
    的分析报告，紧接着 `report generate <TID> -o DIR` 打印一句警告就**用同一个文件名**
    写成 854 字节的基本信息版，且 exit 0。警告不阻断 ⇒ 用户看到的仍是"报告已生成"。
    """

    def test_basic_report_does_not_overwrite_analysis_report(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        out_dir = tmp_path / "out"
        out_dir.mkdir(parents=True)
        # 模拟 analyze 刚落盘的分析报告（同目录、同正式名）
        canonical = out_dir / "task_900001_report.md"
        canonical.write_text("分析产物，不许被覆盖", encoding="utf-8")

        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900001",
                "--config",
                str(cli_config),
                "-o",
                str(out_dir),
            ],
        )
        assert canonical.read_text(encoding="utf-8") == "分析产物，不许被覆盖", (
            "无分析产物的 report generate 覆盖了 analyze 的产物文件"
        )
        basics = list(out_dir.glob("task_900001_basic_report.*"))
        assert len(basics) == 1, f"基本信息版必须另名落盘：{result.output}"

    def test_no_analysis_exits_nonzero(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        """ "只警告不阻断"就是这条链路能静默走完的原因：无分析产物必须非零退出。"""
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900001",
                "--config",
                str(cli_config),
                "-o",
                str(tmp_path / "out"),
            ],
        )
        assert result.exit_code == 1, f"无分析产物却 exit 0：{result.output}"

    def test_with_analysis_keeps_canonical_name_and_zero(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        """反方向：真有分析产物时走正式名、exit 0、内容含标签——不得把止血改成误伤。"""
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "900002",
                "--config",
                str(cli_config),
                "-o",
                str(out_dir),
            ],
        )
        assert result.exit_code == 0, result.output
        canonical = out_dir / "task_900002_report.md"
        assert canonical.exists(), f"带分析产物应走正式名：{result.output}"
        assert "编码环节" in canonical.read_text(encoding="utf-8")


class TestAnalysisFieldAlignment:
    """PUSH7 走查 Minor：`_has_analysis` 的实质键必须始终是渲染面 `_ANALYSIS_FIELDS`
    的子集——两边各自演化后会出现"渲染层认得、判据不认得"（或反之）的错位。"""

    def test_substance_fields_are_subset_of_render_fields(self) -> None:
        from src.cli.commands import report as report_cmd

        assert set(report_cmd._ANALYSIS_SUBSTANCE_FIELDS) <= set(report_cmd._ANALYSIS_FIELDS)


class TestCliBatchNoAnalysisExitsNonzero:
    """PUSH7 走查 Major（A/B 一致）：批量分支与单任务分支同口径——缓存里混有
    无分析单时必须非零退出，否则 CI/脚本无法识别批量产物里的空壳报告。"""

    def test_batch_with_only_basic_tasks_exits_nonzero(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            ["report", "generate", "--config", str(cli_config), "-o", str(out_dir)],
        )
        assert result.exit_code == 1, f"批量全为无分析单却 exit 0：{result.output}"
        assert "*_basic_report" in result.output
        basics = list(out_dir.glob("task_900001_basic_report.*"))
        assert len(basics) == 1, f"基本信息版必须另名落盘：{result.output}"

    def test_batch_mixed_exits_nonzero_but_analysis_report_uses_canonical_name(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        """混合缓存：有分析的单仍走正式名，无分析的单另名 + 整体 exit 1。"""
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            ["report", "generate", "--config", str(cli_config), "-o", str(out_dir)],
        )
        assert result.exit_code == 1, result.output
        canonical = out_dir / "task_900002_report.md"
        assert canonical.exists(), f"带分析产物应走正式名：{result.output}"
        assert "编码环节" in canonical.read_text(encoding="utf-8")
        basic = out_dir / "task_900001_basic_report.md"
        assert basic.exists(), f"无分析产物应另名落盘：{result.output}"

    def test_success_batch_still_exits_zero_when_all_analyzed(
        self, runner: CliRunner, tmp_path: Path
    ) -> None:
        """反方向锁：若缓存里所有单都带分析产物，批量必须回到 exit 0——
        防止"批量一律 exit 1"式的过修。"""
        db_path = tmp_path / "cache.db"
        with CacheManager(db_path=db_path, ttl=3600) as manager:
            manager.save_task(
                900003, {"task_id": 900003, "title": "已分析的单", "description": "d"}
            )
            manager.save_analysis(
                900003,
                {"labels": [{"name": "编码环节", "category": "phase", "confidence": 0.9}]},
            )
        config_path = _write_cli_config(tmp_path, db_path)
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            ["report", "generate", "--config", str(config_path), "-o", str(out_dir)],
        )
        assert result.exit_code == 0, result.output
        assert (out_dir / "task_900003_report.md").exists()


class TestCliBatchAllowPartial:
    """PUSH7b R2 Major（B/C）：批量严格模式提供显式宽松出口——
    --allow-partial 时部分空壳不再整体判死，但警告仍逐单点名。"""

    def test_allow_partial_batch_exits_zero_with_warning(
        self, runner: CliRunner, cli_config: Path, tmp_path: Path
    ) -> None:
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                "--config",
                str(cli_config),
                "-o",
                str(out_dir),
                "--allow-partial",
            ],
        )
        assert result.exit_code == 0, f"--allow-partial 却 exit 非零：{result.output}"
        assert "宽松模式" in result.output
        assert "900001" in result.output, "宽松模式也必须逐单点名"
        basic = out_dir / "task_900001_basic_report.md"
        assert basic.exists(), f"另名落盘不受宽松模式影响：{result.output}"

    def test_default_is_strict(self, runner: CliRunner, cli_config: Path, tmp_path: Path) -> None:
        """不加旗标即严格模式——防止宽松成为默认后空壳报告重新隐身。"""
        result = runner.invoke(
            app,
            ["report", "generate", "--config", str(cli_config), "-o", str(tmp_path / "out")],
        )
        assert result.exit_code == 1, f"默认必须严格：{result.output}"
        assert "--allow-partial" in result.output, "拒绝信息要指出宽松出口"
