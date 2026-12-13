"""改进措施的"可落地性"判定（ROADMAP §1 的判据层）。

## 这个模块解决什么

`src/analysis/root_cause/models.py::ActionableImprovement` 的 `owner` 是**必填字段**，
但 LLM 填什么就收什么。于是"加强测试"、"提高意识"这类空话，只要 `owner` 写了
一个团队名，就能通过字段校验 —— **"字段非空"不等于"可落地"**。

ROADMAP §1 的重启条件写得很谨慎：

> **判据定不出来就不要开工** —— 否则只是给 LLM 再加一次自我肯定

本模块据此采取**保守**路线：**只判能确定性判定的部分**，对拿不准的一律放行
（`UNSURE`）。理由是不对称的：把合理的建议误杀，代价大于放过一条空话。

## 判据（全部可判假，不含主观打分）

### 1. 空泛模式（`VAGUE_PATTERNS`）→ 判不通过

只在 action **整句就是**这类空话时命中（不是"包含即可"）。每条模式都对应
changelog / 历史复盘里真实出现过的空话形态，且**不以"含某个词"为唯一依据**。

### 2. 可枚举动作（`ACTIONABLE_CUES`）→ 判通过

action 里出现"可指认的产物或动作"：新增/修改/删除 + 具体对象（文件、接口、字段、
单测、阈值、检查项）。这是"能被别人照着做出来"的近似判据。

### 3. 两者都不命中 → `UNSURE`

不判不通过，也不判通过。调用方自行决定（见 `ImprovementValidator.summarize`）。

## 为什么不做 LLM 复审

`src/analyzer/review/` 有 Delphi 骨架，但引入 LLM 判"可落地"会带来两个问题：
① 同一输入的结论不稳定，测试无法锁；② 需要额外调用成本与凭据。
ROADMAP 的原话是"可复用……骨架"是**选项之一**，不是要求。本模块先把确定性部分补齐，
LLM 复审可在本模块之上叠加（`Verdict.UNSURE` 的条目就是它的输入面）。

## 调用点

`DeepRootCauseAnalyzer.analyze()` 返回前对 `actionable_improvements` 逐条标注
（见 `src/analysis/root_cause/analyzer.py::_annotate_improvements`），
结果写进 `RootCauseAnalysisResult.improvement_review` —— **有真实读者**，
不是又一个零读者模块（长期门禁：`scripts/scan_zero_reader_assets.py`）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

__all__ = [
    "ACTIONABLE_CUES",
    "VAGUE_PATTERNS",
    "ImprovementVerdict",
    "ImprovementValidator",
    "Verdict",
]


class Verdict(str, Enum):
    """单条改进措施的判定结果。"""

    ACTIONABLE = "actionable"  #: 有可指认的产物/动作
    VAGUE = "vague"  #: 命中空泛模式且无任何可指认动作
    UNSURE = "unsure"  #: 两者都不命中；**不判不通过**，交调用方决定


#: 空泛形态。**只在整句基本就是这些话时命中**（见 `_is_bare_vague`），
#: 不做子串匹配——否则"加强测试覆盖率到 80%"会被误杀。
VAGUE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p)
    for p in (
        # 「加强/提高/重视 + 抽象名词」且后面没有可指认对象
        r"^(?:加强|强化|提高|提升|重视|注重|完善|改进)\s*"
        r"(?:测试|测试覆盖|代码质量|意识|责任心|培训|流程|管理|规范意识|沟通)\s*[。.]?$",
        # 只有方向、没有动作
        r"^(?:加强|重视|注意|关注)\s*(?:相关|这方面|此类|该方面)\s*(?:工作|问题|内容)?\s*[。.]?$",
        # 纯态度表述
        # 「提高 <任意限定词> 意识」——限定词可能是"团队代码质量"这类复合词，
        # 用 `[^。]{0,10}` 允许它，但**必须**以"意识"收尾且整句无其它动作。
        r"^(?:提升|提高|增强)\s*[^。；;]{0,10}?\s*意识\s*[。.]?$",
        # 只有口号
        r"^(?:严格|认真|切实)\s*(?:执行|遵守|落实)\s*(?:规范|流程|制度)\s*[。.]?$",
    )
)

#: 可指认的动作线索：动词 + 一个具体的产物名词。
#: 不要求两者相邻，只要同一句里都出现即可（自然语言里常见"新增 X 的 Y"）。
_VERB_CUES = re.compile(
    r"新增|添加|增加|补充|改为|重构|拆分|抽取|接入|引入|删除|移除|"
    r"加(?:上|入)|编写|补齐|拦截|校验|限制|设置|下调|上调|调大|调小|"
    r"替换|迁移|解耦|加锁|重试|超时|降级|熔断|"
    # `加强/提高/提升` 本身是空话词，但**带上可指认对象时**同样是可落地动作
    # （"把覆盖率提高到 80%"）。是否空泛由 `_is_bare_vague` 的整句判定负责，
    # 不在这里提前排除——否则会误杀这类具体表述。
    r"加强|提高|提升|"
    # `把 X 调到/改为/增加到 …` 这类"改值"表述同样可指认（X 是产物、后接具体值）
    r"把|将|调到|调成|调整为|增加到|减少到|"
    # "对 X 加锁/加限制/加校验" —— 动作在名词之后，靠 `ACTIONABLE_CUES` 的产物半边配合
    r"加(?:分布式)?锁|加限制|加校验|加约束|加索引|加缓存|加(?:事务|重试|超时)"
)
_ARTIFACT_CUES = re.compile(
    r"单测|单元测试|测试用例|集成测试|用例|断言|"
    r"接口|API|字段|表|索引|配置|参数|阈值|常量|枚举|"
    r"文档|注释|checklist|检查项|规范条款|规则|门禁|hook|脚本|"
    r"日志|告警|监控|指标|报警|超时|重试|锁|缓存|事务|"
    r"[A-Za-z_][A-Za-z0-9_]{2,}|[a-z]+_[a-z_]+|"  # 具体标识符（snake_case / 单词）
    r"\d+(?:\.\d+)?\s*(?:%|ms|s|秒|分钟|倍|条|个)"  # 可度量的数字目标
)

#: 供外部文档引用（"可枚举动作"的两半）。
ACTIONABLE_CUES: tuple[re.Pattern[str], ...] = (_VERB_CUES, _ARTIFACT_CUES)


@dataclass(frozen=True)
class ImprovementVerdict:
    """一条改进措施的判定。"""

    index: int
    verdict: Verdict
    reason: str


def _is_bare_vague(action: str) -> bool:
    """action 是否**整句**就是空泛表述（去掉首尾空白与常见标点后）。"""
    text = action.strip().strip("。.;；")
    return any(p.match(text) for p in VAGUE_PATTERNS)


def _has_actionable_cue(action: str) -> bool:
    """action 里是否同时出现"动作动词"与"可指认产物"。"""
    return bool(_VERB_CUES.search(action)) and bool(_ARTIFACT_CUES.search(action))


class ImprovementValidator:
    """逐条判定改进措施是否可落地。

    用法::

        validator = ImprovementValidator()
        verdicts = validator.validate(["加强测试", "新增 order_discount 表的唯一索引"])
        # [ImprovementVerdict(0, VAGUE, ...), ImprovementVerdict(1, ACTIONABLE, ...)]
    """

    def validate(self, actions: list[str]) -> list[ImprovementVerdict]:
        """返回与输入等长的判定列表（保持顺序与下标对应）。"""
        return [self._judge(i, action) for i, action in enumerate(actions)]

    def _judge(self, index: int, action: str) -> ImprovementVerdict:
        if _has_actionable_cue(action):
            return ImprovementVerdict(index, Verdict.ACTIONABLE, "含可指认的动作与产物")
        if _is_bare_vague(action):
            return ImprovementVerdict(index, Verdict.VAGUE, "整句为空泛表述，无可指认产物")
        # 两者都不命中：**不判不通过**。
        return ImprovementVerdict(index, Verdict.UNSURE, "未命中任何判据，需人工或 LLM 复审")

    @staticmethod
    def summarize(verdicts: list[ImprovementVerdict]) -> dict[str, object]:
        """汇总计数，供调用方落进结果对象。

        `vague_indices` 是"确定可判假为空泛"的下标；`unsure_indices` 是待复审面。
        **不给出通过率**——把三态压成一个百分比会诱导"跳过 unsure 就算通过"的误读。
        """
        by = {v: [x.index for x in verdicts if x.verdict is v] for v in Verdict}
        return {
            "total": len(verdicts),
            "actionable_indices": by[Verdict.ACTIONABLE],
            "vague_indices": by[Verdict.VAGUE],
            "unsure_indices": by[Verdict.UNSURE],
        }
