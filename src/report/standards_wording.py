"""`match_mode` → 报告可见说明的唯一事实源（#64 现象 B）。

规范匹配的**空结果有四种完全不同的成因**，而 #56 之前它们在数据层就长得一样。#56 把成因
分开了（`StandardsMatchResult.match_mode`），#64 要求**渲染层把这个区别带出来**：只要匹配
阶段跑过，报告里就必须有"规范匹配"这一节，并说明它为什么是空的。

文案只写在这里，四份渲染面（`single.md.j2` / `single.html.j2` 与两条内联兜底常量）一律渲染
`standards_match_note` 变量 —— 模板里各抄一份就回到"改一处漏三处"（同 #34/#49 的单一事实源口径）。

⚠️ 新增 `match_mode` 取值时必须同步这张表：`tests/report/test_single_report_quality.py`
用文本锁枚举 `standards_matcher` 里出现的模式字面量，漏登记会红。

⚠️ 模式的语义是**"这次实际发生了什么"**，不是"配置里有什么"（issue #75）。
"配了 embedding 但向量召回失败"与"向量召回成功"必须给出不同模式：
前者是 `similarity_degraded_no_embed`，只有后者才是 `similarity_only`。
"""

from __future__ import annotations

# 关键词降级路径的相似度上限，实测值来自 issue #56（阈值 0.55 / 上限约 0.08）
_DEGRADED_CEILING = 0.08

MATCH_MODE_NOTES: dict[str, str] = {
    # 召回 + LLM 精排都跑过：结论本身可信，无需附加说明。
    "llm_rerank": "",
    "similarity_only": (
        "本次仅有向量相似度召回、未经 LLM 精排：以下条款按相关度排序得出，属提示而非违规判定。"
    ),
    "similarity_degraded_no_embed": (
        "⚠️ 本次**配了向量通道但向量召回失败**，实际由关键词字面重合得出（issue #75）："
        "这些条款的相关度分数来自字面重合，不是向量相似度，"
        "与「与某规范相关」没有对应关系，请人工核对后再采信。"
    ),
    "keyword_only": (
        "本次未走向量通道，条款由关键词字面重合得出；该分数与"
        "「与某规范相关」没有对应关系，请人工核对后再采信。"
    ),
    "empty": (
        "分析结论未构成有效查询文本（标题、标签、根因、代码变更均为空），规范匹配没有输入，"
        "因此本节为空。这不代表该故障不违反任何规范，只说明本次没能力判定。"
    ),
    "no_candidates": (
        "已向规范库做向量召回，没有任何条款达到相关度阈值，本节为空是「无相关规范」的判定结果。"
    ),
    "keyword_degraded_no_match": (
        "⚠️ 本次规范召回未走向量通道（无 embedding 凭据），退化为关键词字面重合；"
        f"该路径的相似度阈值结构性不可达（实测上限约 {_DEGRADED_CEILING}，见 issue #56），"
        "故 standard_matches 恒为空。本节属于**没能力判定**，"
        "**不得**读作「该故障不违反任何规范」。"
    ),
}


# "跑过了但没留下条款"的补语：这三条通道**有过候选**，空结果是判定出来的，不是没能力。
# 少了这半句，`similarity_only` 的空与 `keyword_degraded_no_match` 的空在报告里又是一样的外观。
_EMPTY_AFTER_RECALL: dict[str, str] = {
    "llm_rerank": "本次召回的候选经精排后均判定为与该结论无关，故本节无条款——这是判定结果，不是没能力判定。",
    "similarity_only": (
        "本次召回的候选没有达到相似度阈值（0.55），故本节无条款——这是判定结果，不是没能力判定。"
    ),
    "similarity_degraded_no_embed": (
        "向量召回失败后回落到关键词通道，该通道的候选没有达到阈值，"
        "故本节无条款——这**不是**「无相关规范」的判定结果。"
    ),
    "keyword_only": "关键词通道跑过但没有条款达到阈值，故本节无条款。",
}


#: 有匹配结果时无需任何说明的模式（精排态连通道都不必说）。
_SILENT_WHEN_HAS_MATCHES = frozenset({"llm_rerank"})


def _unregistered(mode: str) -> str:
    """未登记模式的占位说明——**不静默**，把模式名写出来。"""
    return (
        f"规范匹配以未登记的模式结束（match_mode={mode}），"
        "本报告无法解释该状态，请核对 src/report/standards_wording.py 是否缺登记。"
    )


def _empty_note(mode: str, note: str) -> str:
    """空结果时把"这个空是怎么来的"补语接在主说明后面（无补语则原样返回）。"""
    suffix = _EMPTY_AFTER_RECALL.get(mode, "")
    return " ".join(part for part in (note, suffix) if part).strip()


def _note_for(mode: str, has_matches: bool) -> str:
    """已知模式下的说明：有结果只给通道说明，空结果再补一句成因。"""
    note = MATCH_MODE_NOTES[mode]
    if has_matches:
        return note
    return _empty_note(mode, note)


def build_match_note(mode: str | None, *, has_matches: bool = False) -> str:
    """把 `match_mode` 翻成报告里可见的一句话；`None` 表示匹配阶段没跑。

    有结果时只说通道（精排态连通道都不必说）；**空结果时还要补一句"这个空是怎么来的"**，
    否则 `similarity_only`（召回过、都没到阈值）与 `keyword_degraded_no_match`（压根没能力）
    在报告里又会长成同一种外观——那正是 #64 要消灭的东西。
    未登记的模式**不静默**：返回带模式名的占位说明。
    """
    if mode is None:
        return ""
    if mode in _SILENT_WHEN_HAS_MATCHES and has_matches:
        return ""
    if mode not in MATCH_MODE_NOTES:
        return _unregistered(mode)
    return _note_for(mode, has_matches)
