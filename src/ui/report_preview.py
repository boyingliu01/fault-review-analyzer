"""报告预览与下载渲染（从 streamlit_app.py 拆出，Gate 4 large-file，2026-12-17）。

`_cache_db_path`（读配置定位 cache.db）→ `_load_report_content`（与 CLI
`report generate` 同源渲染）→ `_render_report_preview` / `_render_report_download`
是 #18b"报告预览"的一条完整链，与 UI 其余部分只通过
`FaultAnalysisUI._render_report_section` 相接，故整块搬出（连 `_REPORT_MIME`
映射——它的唯一读者就是下载按钮）。

⚠️ 同 detail_panels：只有 `import streamlit as st` 与类型导入，**没有模块级 `st`
副作用**；函数体原样搬运，含 `_render_report_preview` 内部的延迟 `import json`
（本仓的延迟 import 纪律随代码走）。
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from src.cache import CacheManager
from src.config import ConfigManager
from src.report import REPORT_FILE_EXTENSIONS, ReportFormat
from src.report.single_render import render_single_report, single_stem

_REPORT_MIME = {
    ReportFormat.MARKDOWN: "text/markdown",
    ReportFormat.HTML: "text/html",
    ReportFormat.JSON: "application/json",
}


def _cache_db_path() -> Path | None:
    """读配置拿到 cache.db_path；配置不可用时提示并返回 None。"""
    try:
        config = ConfigManager(None).load(validate=False)
        return Path(config.cache.db_path)
    except Exception as e:
        st.warning(f"报告生成需要读取配置（cache.db_path），当前环境不可用：{e}")
        return None


def _load_report_content(urid: int, fmt: ReportFormat) -> tuple[str, dict] | None:
    """渲染单起报告内容；缓存未命中或渲染失败时提示并返回 None。"""
    cache_path = _cache_db_path()
    if cache_path is None:
        return None
    try:
        with CacheManager(db_path=cache_path) as cache_manager:
            return render_single_report(cache_manager, urid, fmt)
    except LookupError:
        st.warning(
            f"工单 {urid} 不在缓存（cache.task 表）——请先执行 "
            f"`fault-analyzer fetch`/`analyze`，再回来生成报告"
        )
    except Exception as e:
        st.warning(f"报告生成失败：{e}")
    return None


def _render_report_preview(content: str, fmt: ReportFormat) -> None:
    """渲染报告预览（按格式选用 markdown / json / code 展示）。"""
    with st.expander("👁 报告预览", expanded=False):
        if fmt == ReportFormat.MARKDOWN:
            st.markdown(content)
        elif fmt == ReportFormat.JSON:
            import json

            try:
                st.json(json.loads(content))
            except json.JSONDecodeError:  # pragma: no cover - generate_single 恒产合法 JSON
                st.code(content, language="json")
        else:
            st.code(content, language="html")


def _render_report_download(urid: int, content: str, fmt: ReportFormat, analysis: dict) -> None:
    """渲染报告下载按钮（文件名与 CLI 落盘同源）。"""
    st.download_button(
        "⬇️ 下载报告",
        data=content.encode("utf-8"),
        file_name=f"{single_stem(analysis, urid)}.{REPORT_FILE_EXTENSIONS[fmt]}",
        mime=_REPORT_MIME[fmt],
        key=f"report_download_{urid}",
    )
