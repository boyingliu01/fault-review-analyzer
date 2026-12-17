"""缺陷详情各栏目的 Streamlit 渲染（从 streamlit_app.py 拆出，Gate 4 large-file，2026-12-17）。

根因 / 违规 / 违规复审 / Delphi 复审 / 结论域复审 / 改进建议 / 深度根因（5 层追问）/
图片证据——明细选中后右侧那一列的栏目渲染全是**纯展示函数**（入参 detail dict、
经 `st` 写出），与批次导览、筛选联动、图表事件无关，故整块搬出。

⚠️ 本模块只有 `import streamlit as st` 与类型导入，**没有任何模块级 `st` 调用**：
`st.set_page_config` 等副作用仍留在 streamlit_app.py 的模块级，`AppTest.from_file`
的加载面不变。streamlit_app.py 顶部 import 本模块并继续导出这些名字，既有导入与
调用面一行都不用改。
"""

from __future__ import annotations

from typing import Any

import streamlit as st


def _as_dict(value: Any) -> dict:
    """把可能不是 dict 的字段归一成 dict（None / 非 dict 都当空 dict）。"""
    if not isinstance(value, dict):
        return {}
    return value


def _as_dict_list(value: Any) -> list:
    """把可能是 None 的列表字段归一成 list（None 当空列表）。"""
    return list(value or [])


# 违规域 Delphi 复审裁决 → 中文
_VIOLATION_VERDICT_CN = {
    "violation": "违规成立",
    "false_positive": "误报（撤销）",
    "insufficient_evidence": "证据不足（撤销）",
    "diverged": "专家分歧（待人工裁决）",
}

# 结论域复审条目裁决 → 中文（比 `_CONCLUSION_VERDICT_CN` 多"反证成立"的措辞）
_CONCLUSION_ITEM_VERDICT_CN = {
    "confirmed": "复审确认",
    "refuted": "复审撤销（反证成立）",
    "insufficient_evidence": "复审撤销（证据不足）",
    "diverged": "专家分歧（待人工裁决）",
}


# 根因条目的复审标注（verdict → " — 后缀"；未列出的裁决不加后缀）
_ROOT_CAUSE_SUFFIX = {
    "confirmed": " — 复审确认",
    "diverged": " — 专家分歧，待人工裁决",
    "refuted": " — 复审撤销",
    "insufficient_evidence": " — 复审撤销（证据不足）",
}


def _root_cause_suffix(verdict: str, conclusion_review: dict) -> str:
    """根因条目的复审标注（复审失败时覆盖 diverged 的常规文案）。"""
    if verdict == "diverged" and conclusion_review.get("reviewer_error"):
        return " — 复审失败待人工"
    return _ROOT_CAUSE_SUFFIX.get(verdict, "")


def _echo_conclusion_status(conclusion_review: dict) -> None:
    """根因区顶部的结论域复审状态提示（三态：待重建 / 未复审 / 已复审无提示）。"""
    if conclusion_review.get("conclusion_status") == "pending_rebuild":
        st.warning("⚠️ 本单复盘结论已全部被结论域复审撤销，标记待人工重建（不自动重算）")
    elif not conclusion_review:
        st.caption("结论未经结论域 Delphi 复审（未启用或复审前数据）")


def _render_root_cause_item(rc: dict, conclusion_review: dict) -> None:
    """渲染单条根因（含结论域裁决标注与证据）。"""
    verdict = rc.get("conclusion_verdict", "")
    st.markdown(
        f"- **[{rc.get('cause_type', '')}]** {rc.get('description', '')}"
        f"{_root_cause_suffix(verdict, conclusion_review)}"
    )
    if rc.get("evidence"):
        st.caption("证据: " + "; ".join(str(e)[:100] for e in rc["evidence"][:3]))


def _render_root_causes(detail: dict, conclusion_review: dict) -> None:
    """渲染根因区块（含结论域复审状态）。"""
    # 根因（含结论域复审状态：pending_rebuild 顶部提示 + 未复审标记 + 条目裁决标注）
    st.markdown("#### 根因分析")
    _echo_conclusion_status(conclusion_review)
    for rc in _as_dict_list(detail.get("root_causes")):
        _render_root_cause_item(rc, conclusion_review)


def _render_violations(detail: dict) -> None:
    """渲染规范违规区块。"""
    st.markdown("#### 规范违规")
    violations = _as_dict_list(detail.get("violations"))
    if not violations:
        st.info("无规范违规")
        return
    for v in violations:
        st.markdown(
            f"- **{v.get('rule_id', '')}**: {v.get('rule_name', '')} "
            f"(严重度: {v.get('severity', '')})"
        )
        if v.get("justification"):
            st.caption(f"认定说明: {v['justification']}")


def _render_violation_review_item(item: dict) -> None:
    """渲染单条违规认定复核记录。"""
    st.markdown(
        f"- **[{item.get('rule_id', '')}] {item.get('rule_name', '')}**"
        f" — 处置: {item.get('disposition', '')}"
    )
    orig_ev = _as_dict_list(item.get("original_evidence"))
    if orig_ev:
        st.caption("原证据: " + " ｜ ".join(str(e)[:120] for e in orig_ev[:3]))
    if item.get("reason"):
        st.caption(f"认定说明: {item['reason']}")


def _render_violation_review_header(review: dict) -> None:
    """违规认定复核记录的头部（时间/复核方/范围/方法/结论）。"""
    st.caption(f"复核时间: {review.get('reviewed_at', '')} ｜ 复核方: {review.get('reviewer', '')}")
    for key, label in (("scope", "核查范围"), ("method", "复核方法")):
        if review.get(key):
            st.caption(f"{label}: {review[key]}")
    if review.get("conclusion"):
        st.markdown(f"**结论**: {review['conclusion']}")


def _render_violation_review(detail: dict) -> None:
    """渲染违规认定复核记录（人工/程序复核的审计线索，有记录时展示）。"""
    review = _as_dict(detail.get("violation_review"))
    if not review:
        return
    with st.expander("🧾 违规认定复核记录", expanded=False):
        _render_violation_review_header(review)
        for item in _as_dict_list(review.get("items")):
            _render_violation_review_item(item)


def _render_delphi_item(item: dict) -> None:
    """渲染单一违规的 Delphi 裁决与各专家意见。"""
    verdict = item.get("final_verdict", "")
    st.markdown(
        f"- **[{item.get('rule_id', '')}]** → "
        f"**{_VIOLATION_VERDICT_CN.get(verdict, verdict)}**"
        f"（共识: {'是' if item.get('consensus') else '否'}，"
        f"{item.get('rounds', '')}轮）"
    )
    if item.get("reason"):
        st.caption(f"裁决理由: {item['reason']}")
    for op in _as_dict_list(item.get("opinions")):
        op_verdict = op.get("verdict", "")
        st.caption(
            f"　· 专家[{op.get('reviewer', '')}] R{op.get('round', '')}: "
            f"{_VIOLATION_VERDICT_CN.get(op_verdict, op_verdict)}"
            f" — {str(op.get('reason', ''))[:120]}"
        )


def _render_delphi_review(detail: dict) -> None:
    """渲染违规 Delphi 复审记录（多专家匿名共识裁决，固化于复盘引擎）。"""
    delphi = _as_dict(detail.get("delphi_review"))
    if not delphi.get("items"):
        return
    with st.expander("⚖️ 违规 Delphi 复审（多专家共识）", expanded=False):
        st.caption(
            f"复审时间: {delphi.get('reviewed_at', '')} ｜ 方法: "
            f"{delphi.get('method', '')} ｜ 专家: "
            f"{', '.join(delphi.get('reviewers', []))}（独立匿名会话）"
        )
        for item in _as_dict_list(delphi.get("items")):
            _render_delphi_item(item)
        manual = _as_dict(delphi.get("manual_review"))
        if manual:
            st.caption(f"人工核查: {manual.get('reviewer', '')}")
            for m in _as_dict_list(manual.get("items")):
                st.caption(f"　· [{m.get('rule_id', '')}] {m.get('reason', '')}")


def _render_conclusion_item(item: dict) -> None:
    """渲染单条结论域复审裁决。"""
    verdict = item.get("final_verdict", "")
    st.markdown(
        f"- **[{item.get('cause_type', '')}]** → "
        f"**{_CONCLUSION_ITEM_VERDICT_CN.get(verdict, verdict)}**"
        f"（共识: {'是' if item.get('consensus') else '否'}，"
        f"{item.get('rounds', '')}轮）"
    )
    if item.get("reason"):
        st.caption(f"裁决理由: {item['reason']}")


def _render_revoked_item(item: dict) -> None:
    """渲染单条被撤销的结论。"""
    st.markdown(
        f"- ~~**[{item.get('cause_type', '')}]** {str(item.get('description', ''))[:80]}~~ 已撤销"
    )
    if item.get("conclusion_reason"):
        st.caption(f"撤销理由: {item['conclusion_reason']}")


def _echo_conclusion_warnings(conclusion_review: dict) -> None:
    """结论域复审的两条警告（互相独立，可同时出现）。"""
    if conclusion_review.get("reviewer_error"):
        st.warning("复审专家全部调用失败，结论未经真实复核（保守保留），待人工甄别")
    if conclusion_review.get("conclusion_status") == "pending_rebuild":
        st.warning("本单复盘结论已全部撤销，标记待人工重建（不自动重算）")


def _render_conclusion_review(conclusion_review: dict) -> None:
    """渲染结论域复审记录（多专家匿名共识裁决复盘结论）。"""
    if not (conclusion_review.get("items") or conclusion_review.get("revoked")):
        return
    with st.expander("🧠 结论域 Delphi 复审（多专家共识）", expanded=False):
        st.caption(
            f"复审时间: {conclusion_review.get('reviewed_at', '')} ｜ 方法: "
            f"{conclusion_review.get('method', '')}"
        )
        _echo_conclusion_warnings(conclusion_review)
        for item in _as_dict_list(conclusion_review.get("items")):
            _render_conclusion_item(item)
        for item in _as_dict_list(conclusion_review.get("revoked")):
            _render_revoked_item(item)


_PRIORITY_LABEL = {"high": "🔴高", "medium": "🟡中"}


def _render_improvement(imp: dict) -> None:
    """渲染单条改进建议。"""
    priority = _PRIORITY_LABEL.get(str(imp.get("priority")), "🟢低")
    st.markdown(f"- **[{priority}] {imp.get('measure', '')}**")
    if imp.get("acceptance_criteria"):
        st.caption(f"验收标准: {imp['acceptance_criteria']}")
    if imp.get("rule_ids"):
        st.caption(f"关联规范: {', '.join(imp['rule_ids'])}")


def _render_improvements(detail: dict) -> None:
    """渲染改进建议区块。"""
    st.markdown("#### 改进建议")
    for imp in _as_dict_list(detail.get("improvements")):
        _render_improvement(imp)


def _render_deep_meta(deep: dict) -> None:
    """渲染深度根因的顶层元信息（问题分类 / 初步归因）。"""
    meta_bits = (
        [f"问题分类: **{deep['problem_category']}**"] if deep.get("problem_category") else []
    )
    if deep.get("initial_cause"):
        meta_bits.append(f"初步归因: {deep['initial_cause']}")
    if meta_bits:
        st.markdown(" · ".join(meta_bits))


def _render_deep_layers(deep: dict) -> None:
    """渲染 5 层追问明细。"""
    for rc in _as_dict_list(deep.get("deep_root_causes")):
        title_head = str(rc.get("root_cause", ""))[:60]
        with st.expander(f"[{rc.get('layer', '')}] {title_head}"):
            st.markdown(f"**为什么**: {rc.get('why_reason', '')}")
            st.caption(f"证据: {rc.get('evidence', '')}")


def _render_deep_actions(deep: dict) -> None:
    """渲染可落地改进行动。"""
    acts = _as_dict_list(deep.get("actionable_improvements"))
    if not acts:
        return
    st.markdown("**可落地改进行动:**")
    for a in acts:
        st.markdown(
            f"- [{a.get('priority', '')}] ({a.get('type', '')} → 责任方: {a.get('owner', '')}) "
            f"{a.get('action', '')}"
        )


def _render_requirement_check(deep: dict) -> None:
    """渲染需求-测试传导链例行检查结论（旧数据无此字段时隐藏）。"""
    req_check = _as_dict(deep.get("requirement_check"))
    if not req_check:
        return
    st.markdown("**需求-测试传导链例行检查:**")
    st.markdown(
        f"- 需求源头规则定义: **{req_check.get('rule_defined_in_requirement', '证据不足')}**"
        f" ｜ 测试覆盖: **{req_check.get('test_covered', '证据不足')}**"
    )
    conclusion = str(req_check.get("conclusion", "")).strip()
    if conclusion:
        st.caption(conclusion)


def _render_deep_root_causes(detail: dict) -> None:
    """渲染深度根因分析（5 层追问）区块。"""
    deep = _as_dict(detail.get("deep_root_causes"))
    if not deep:
        return
    st.markdown("#### 深度根因分析（5层追问）")
    _render_deep_meta(deep)
    _render_deep_layers(deep)
    _render_deep_actions(deep)
    checks = _as_dict_list(deep.get("checklist_recommendations"))
    if checks:
        st.caption("Checklist 建议: " + " ｜ ".join(str(c) for c in checks[:6]))
    _render_requirement_check(deep)


def _render_image_evidence(detail: dict) -> None:
    """渲染图片证据（截图提取内容）。"""
    img_ev = detail.get("image_evidence")
    if not img_ev:
        return
    with st.expander("📷 图片证据（截图提取内容）", expanded=False):
        st.text(str(img_ev)[:4000])
