"""重复单识别引擎（三层优先级）。

背景：主分支与现网分支各开一单修复（如 900001/900002），处理内容
与代码修改基本一致，独立复盘产出不一致结论。识别三层优先级：

- 第〇层 issue no 相同（泄漏缺陷复盘映射表 urId->Issue No）：确定性关联，
  组内主单已有复盘结论即直接复用，不比对内容（原始 issue 相同即同一问题）
- 第一层显式 relationship（内部平台 relatedTaskList，当前 API 未填充、预留）：
  内容过候选门槛即复用
- 第二层内容相似度：desc>=STRONG_DESC_SIM 或 diff>=STRONG_DIFF_SIM -> strong
  自动复用；过候选门槛但未达强一致 -> borderline 出清单人工确认

主从规则（组内/对内复用来源）：已有复审结论优先 -> createdDate 更早 ->
task_id 更小（结论确定性优先，其余保证可复现）。
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

TITLE_SIM_THRESHOLD = 0.60  # 内容层粗筛：title 相似度
PAIR_SIM_THRESHOLD = 0.75  # 内容层候选判定：max(title, desc)
STRONG_DESC_SIM = 0.90  # 强一致：desc
STRONG_DIFF_SIM = 0.80  # 强一致：diff 佐证（须双方均有 diff）

# description 参与相似度计算的截断长度（清洗后再切片）
_DESC_SLICE = 800

# 单据模板噪音：图片 markdown（截图无业务文字）、描述固定段落标题、
# 标题尾部产品版本号全角括号段（如 （ExampleProduct_DRM_Product_R9.0_ExampleCustomer-0313））。
# 同项目所有单据共享这些片段，会把字符相似度撑过候选门槛（回归
# 900004~900003 误报），剥离后相似度反映业务内容。
_IMG_MARKDOWN_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_SECTION_HEADING_RE = re.compile(r"###\s*(?:重现步骤|测试结果|期望结果)[：:]?")
_TITLE_VERSION_RE = re.compile(r"（ExampleProduct[^）]*）")


def _normalize(text: str) -> str:
    """剥离单据模板噪音，使相似度计算只看业务内容。"""
    text = _IMG_MARKDOWN_RE.sub("", text)
    text = _SECTION_HEADING_RE.sub("", text)
    return _TITLE_VERSION_RE.sub("", text)


@dataclass(frozen=True)
class TaskCandidate:
    """重复单识别所需的单据元数据（任务数据 + 结论记录 + issue no）。"""

    task_id: int
    title: str = ""
    description: str = ""
    diffs: tuple[str, ...] = ()
    related_task_nos: tuple[str, ...] = ()
    has_reviewed_conclusion: bool = False
    created_date: str = ""
    issue_no: str = ""


@dataclass(frozen=True)
class RelatedPair:
    """一组复用关系：slave 的复盘结论替换为 master 的结论。"""

    master_id: int
    slave_id: int
    title_sim: float
    desc_sim: float
    diff_sim: float
    verdict: str  # "strong" | "borderline"
    source: str  # "issue_no" | "explicit" | "content"


@dataclass(frozen=True)
class _Match:
    """候选匹配明细（不含主从方向）。"""

    other: TaskCandidate
    title_sim: float
    desc_sim: float
    diff_sim: float
    verdict: str
    source: str

    def rank(self) -> tuple[float, float, float]:
        return (self.desc_sim, self.diff_sim, self.title_sim)


def _similarity(a: str, b: str) -> float:
    """文本相似度（difflib SequenceMatcher，autojunk 关闭）。"""
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _as_dict(value: Any) -> dict[str, Any]:
    """把可能是 None 的映射归一成 dict（cache 数据里字段缺失与 None 都算"没有"）。"""
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    """把可能是 None 的序列归一成 list。

    ⚠️ 不只认 `list`：cache 里这些字段可能是 tuple 或任意可迭代容器，
    旧实现用 `value or ()` 接受全部有值容器，这里保持同口径。
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (tuple, set, frozenset)):
        return list(value)
    return []


def _is_reviewed(
    progress_record: dict[str, Any] | None,
) -> bool:
    """已复盘判定：`conclusion_review.reviewed_at` 存在**且**顶层 `root_causes` 非空。"""
    review = _as_dict(_as_dict(progress_record).get("conclusion_review"))
    if not review.get("reviewed_at"):
        return False
    return bool(_as_dict(progress_record).get("root_causes"))


def _diffs_of(task_data: dict[str, Any]) -> tuple[str, ...]:
    """该单所有 commit 的非空 diff。"""
    commits = _as_list(_as_dict(task_data.get("development")).get("commits"))
    return tuple(str(c.get("diff") or "") for c in commits if c.get("diff"))


def _opt_str(value: Any) -> str:
    """取 str 字段，None / 空都归一成空串（cache 里字段可能缺失）。"""
    return str(value or "")


def candidate_from_task(
    task_data: dict[str, Any],
    progress_record: dict[str, Any] | None = None,
    issue_no: str = "",
) -> TaskCandidate:
    """从 cache 任务 dict（+ progress 结论记录 + issue no）构造识别候选。

    已复盘判定沿用 progress 记录真实结构：conclusion_review.reviewed_at
    存在且顶层 root_causes 非空。
    """
    return TaskCandidate(
        task_id=int(task_data.get("task_id", 0) or 0),
        title=_opt_str(task_data.get("title")),
        description=_opt_str(task_data.get("description")),
        diffs=_diffs_of(task_data),
        related_task_nos=tuple(str(x) for x in _as_list(task_data.get("related_task_nos"))),
        has_reviewed_conclusion=_is_reviewed(progress_record),
        created_date=_opt_str(task_data.get("create_time")),
        issue_no=issue_no,
    )


class DuplicateDetector:
    """重复单识别：issue no 层 + 显式关系层 + 内容相似度层。"""

    def resolve_master(self, a: TaskCandidate, b: TaskCandidate) -> int:
        """主从规则：复审结论优先 -> createdDate 更早 -> task_id 更小。"""
        if a.has_reviewed_conclusion != b.has_reviewed_conclusion:
            return a.task_id if a.has_reviewed_conclusion else b.task_id
        if a.created_date != b.created_date:
            return a.task_id if a.created_date < b.created_date else b.task_id
        return min(a.task_id, b.task_id)

    def _issue_no_pair(
        self, target: TaskCandidate, other: TaskCandidate, match: _Match
    ) -> RelatedPair | None:
        """第〇层确定性关联的可复用对；不构成可复用时返回 None。

        主单须已有复审结论且不是 target 自己。
        """
        if not other.has_reviewed_conclusion:
            return None
        if self.resolve_master(target, other) != other.task_id:
            return None
        return self._pair(target, match, other.task_id)

    def _classify_candidate(
        self, target: TaskCandidate, other: TaskCandidate
    ) -> tuple[RelatedPair | None, _Match | None]:
        """对单个候选做一次 `_match`，返回 `(第〇层可复用对, 内容层候选 match)`。

        两者互斥：第〇层命中时内容层为 None（确定性关联不参与 best 竞争）。
        """
        if other.task_id == target.task_id:
            return None, None
        match = self._match(target, other)
        if match is None:
            return None, None
        if match.source == "issue_no":
            return self._issue_no_pair(target, other, match), None
        return None, match

    @staticmethod
    def _better(current: _Match | None, candidate: _Match | None) -> _Match | None:
        """内容层 best 竞争：rank 更高者胜；候选为 None 时保留当前。"""
        if candidate is None:
            return current
        if current is None:
            return candidate
        return candidate if candidate.rank() > current.rank() else current

    def _best_content_match(
        self, target: TaskCandidate, candidates: Sequence[TaskCandidate]
    ) -> tuple[RelatedPair | None, _Match | None]:
        """一趟扫描同时得到 `(第〇层可复用对, 内容层最佳 match)`。

        第〇层命中即终止（确定性关联优先于内容层比较）。
        """
        best: _Match | None = None
        for c in candidates:
            pair, match = self._classify_candidate(target, c)
            if pair is not None:
                return pair, None
            best = self._better(best, match)
        return None, best

    def find_related(
        self, target: TaskCandidate, candidates: Sequence[TaskCandidate]
    ) -> RelatedPair | None:
        """为 target 找可复用结论的关联单（最佳候选），无则 None。

        target 自身为主单（对方均无可复用结论）时返回 None——此时应正常
        走复盘流程，其结论将作为后续关联单的复用来源。
        """
        pair, best = self._best_content_match(target, candidates)
        if pair is not None:
            return pair
        if best is None:
            return None
        master_id = self.resolve_master(target, best.other)
        if master_id == target.task_id:
            return None
        return self._pair(target, best, master_id)

    def _issue_no_group_pairs(
        self, members: list[TaskCandidate]
    ) -> tuple[list[RelatedPair], set[int]]:
        """一个 issue_no 组内的配对（主从判定）。

        返回 `(pairs, covered_ids)`。组内无已复盘主单时返回 `([], set())`
        ——无可复用结论，这些单应留到内容层继续扫描。
        """
        if len(members) < 2:
            return [], set()
        # 主从排序：已复盘优先 -> created_date 更早 -> task_id 更小
        ordered = sorted(
            members,
            key=lambda x: (not x.has_reviewed_conclusion, x.created_date, x.task_id),
        )
        master = ordered[0]
        if not master.has_reviewed_conclusion:
            return [], set()
        deterministic = _Match(
            other=master,
            title_sim=1.0,
            desc_sim=1.0,
            diff_sim=1.0,
            verdict="strong",
            source="issue_no",
        )
        pairs = [self._pair(m, deterministic, master.task_id) for m in ordered[1:]]
        return pairs, {m.task_id for m in members}

    def _ordered_pair(self, a: TaskCandidate, b: TaskCandidate, match: _Match) -> RelatedPair:
        """按主从规则把 (a, b) 归一成 `RelatedPair`（slave 为从句单）。"""
        master, slave = (a, b) if self.resolve_master(a, b) == a.task_id else (b, a)
        return self._pair(slave, match, master.task_id)

    def _content_layer_pairs(self, rest: Sequence[TaskCandidate]) -> list[RelatedPair]:
        """内容相似度层：剩余单两两扫描，按主从方向生成配对。"""
        pairs: list[RelatedPair] = []
        for i, a in enumerate(rest):
            for b in rest[i + 1 :]:
                m = self._match(a, b)
                if m is None or m.source == "issue_no":
                    # issue 层配对已在前段完整处理（含组内无已复盘主单
                    # 时不生成配对的语义），此处不再二次命中
                    continue
                pairs.append(self._ordered_pair(a, b, m))
        return pairs

    @staticmethod
    def _group_by_issue(
        candidates: Sequence[TaskCandidate],
    ) -> dict[str, list[TaskCandidate]]:
        """按 issue_no 分组；无 issue_no 的单不进任何组（留给内容层）。"""
        by_issue: dict[str, list[TaskCandidate]] = defaultdict(list)
        for c in candidates:
            if c.issue_no:
                by_issue[c.issue_no].append(c)
        return dict(by_issue)

    def find_all_pairs(self, candidates: Sequence[TaskCandidate]) -> list[RelatedPair]:
        """全量扫描：issue no 组配对（主从判定）+ 剩余单内容层两两扫描。

        issue 层覆盖的单（含主单）不再参与内容层，避免同一对重复配对。
        内容层可能返回 borderline 对，由调用方决定自动复用（strong）或
        出清单人工确认（borderline）。
        """
        pairs: list[RelatedPair] = []
        covered: set[int] = set()
        for members in self._group_by_issue(candidates).values():
            group_pairs, group_covered = self._issue_no_group_pairs(members)
            pairs.extend(group_pairs)
            covered.update(group_covered)
        rest = [c for c in candidates if c.task_id not in covered]
        pairs.extend(self._content_layer_pairs(rest))
        return pairs

    @staticmethod
    def _verdict_source(explicit: bool, desc_sim: float, diff_sim: float) -> tuple[str, str]:
        """判定 (verdict, source)：显式关系最优先，其次描述/ diff 强佐证，余为 borderline。"""
        if explicit:
            return "strong", "explicit"
        if desc_sim >= STRONG_DESC_SIM or diff_sim >= STRONG_DIFF_SIM:
            return "strong", "content"
        return "borderline", "content"

    @staticmethod
    def _is_explicit(a: TaskCandidate, b: TaskCandidate) -> bool:
        """显式关系层：任一方的 related_task_nos 点名了对方 task_id。"""
        return str(b.task_id) in a.related_task_nos or str(a.task_id) in b.related_task_nos

    @staticmethod
    def _diff_similarity(a: TaskCandidate, b: TaskCandidate) -> float:
        """diff 相似度；diff 强佐证须双方均有 diff（单边无 diff 不构成佐证）。"""
        if not (a.diffs and b.diffs):
            return 0.0
        return _similarity("\n".join(a.diffs), "\n".join(b.diffs))

    @staticmethod
    def _title_similarity(a: TaskCandidate, b: TaskCandidate) -> float:
        return _similarity(_normalize(a.title), _normalize(b.title))

    @staticmethod
    def _desc_similarity(a: TaskCandidate, b: TaskCandidate) -> float:
        return _similarity(
            _normalize(a.description)[:_DESC_SLICE], _normalize(b.description)[:_DESC_SLICE]
        )

    @staticmethod
    def _passes_threshold(explicit: bool, t_sim: float, d_sim: float) -> bool:
        """内容层门槛：非显式关系要求标题过 TITLE_SIM_THRESHOLD，且标题/描述至少一个
        过 PAIR_SIM_THRESHOLD。"""
        if not explicit and t_sim < TITLE_SIM_THRESHOLD:
            return False
        return max(t_sim, d_sim) >= PAIR_SIM_THRESHOLD

    def _match(self, a: TaskCandidate, b: TaskCandidate) -> _Match | None:
        """两单关联判定（不含主从方向）。"""
        if a.issue_no and a.issue_no == b.issue_no:
            # 第〇层：issue no 相同即确定性关联，直接复用不比对内容
            return _Match(
                other=b,
                title_sim=1.0,
                desc_sim=1.0,
                diff_sim=1.0,
                verdict="strong",
                source="issue_no",
            )
        explicit = self._is_explicit(a, b)
        t_sim = self._title_similarity(a, b)
        d_sim = self._desc_similarity(a, b)
        if not self._passes_threshold(explicit, t_sim, d_sim):
            return None
        f_sim = self._diff_similarity(a, b)
        verdict, source = self._verdict_source(explicit, d_sim, f_sim)
        return _Match(
            other=b,
            title_sim=t_sim,
            desc_sim=d_sim,
            diff_sim=f_sim,
            verdict=verdict,
            source=source,
        )

    def _pair(self, target: TaskCandidate, m: _Match, master_id: int) -> RelatedPair:
        return RelatedPair(
            master_id=master_id,
            slave_id=target.task_id,
            title_sim=m.title_sim,
            desc_sim=m.desc_sim,
            diff_sim=m.diff_sim,
            verdict=m.verdict,
            source=m.source,
        )
