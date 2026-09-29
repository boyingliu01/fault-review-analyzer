"""交付政策清单（scripts/delivery_policy.py）的静态自一致性锁。

为什么需要：清单是**手工记账**的账本。核对它与实物是否相符只有 verify_delivery.py，
而那个脚本依赖 `fix/pre-share-blockers` 与 `internal-open-source` 两条 ref、跑一次要
重构两遍全树，只适合交付前手工执行。账本内部先自相矛盾（同一路径既"必须入包"又"被排除"、
既"覆盖成 oracle 版"又"登记为有意差异"）却是纯文本就能判定的，这类违例越早拦下越便宜——
它们不会让构建立刻产出错东西，只会让**下次手工核对时**报出一堆看不出原因的红。

本文件只测"不需要 git ref 就能判定"的子集；覆盖是否为 no-op、清单是否漏记真实漂移，
分别由 build_delivery_tree 的 fail-closed 断言与 verify_delivery.py 负责。
"""

from __future__ import annotations

import functools
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import delivery_policy as P  # noqa: E402
from scripts.build_delivery_tree import is_excluded  # noqa: E402

# 构建器保证出现在交付树 T' 里的路径面：它们与排除面互斥是政策文件的基本前提
_MUST_APPEAR_IN_T: tuple[str, ...] = ("MUST_INCLUDE", "REINSTATE_FILES", "OVERRIDE_FILES")


def _paths_of(face_name: str) -> frozenset[str]:
    return frozenset(getattr(P, face_name))


@pytest.mark.parametrize("face_name", _MUST_APPEAR_IN_T)
def test_must_appear_faces_are_not_excluded(face_name: str) -> None:
    """写进"必须入包"面、又被排除规则命中且无例外放行 = 两条记录互相抵消。

    失效方向很安静：构建走排除分支把文件丢掉，A3 完整性断言随即报"缺失"，
    改的人只看到"清单说要有、代码说不要"，不知道是哪一条记录写错。
    """
    offenders = {
        path
        for path in _paths_of(face_name)
        if is_excluded(path) and path not in P.EXCLUDE_FILE_EXCEPTIONS
    }
    assert not offenders, f"{face_name} 中的路径被排除面命中且未例外放行：{sorted(offenders)}"


def test_intentional_diff_has_no_excluded_path() -> None:
    """INTENTIONAL_DIFF 描述"T' 与 oracle 两侧都在、内容不同"，被排除的路径压根不进 T'。

    条目还留在清单里说明该路径的裁定变了却没改账：下次真需要它入包时，排除面会赢
    （构建先判排除），清单里写着的理由就成了假话。
    """
    offenders = {path for path in P.INTENTIONAL_DIFF if is_excluded(path)}
    assert not offenders, f"INTENTIONAL_DIFF 含被排除路径：{sorted(offenders)}"


def test_override_and_intentional_diff_are_disjoint() -> None:
    """OVERRIDE_FILES 的目的是"取 pre-share 版以复现 oracle 字节"，与"有意不同"矛盾。

    这条锁的是本批真实踩到的耦合：把某路径从 OVERRIDE 摘掉，它会立刻变成
    T' ↔ oracle 的新差异，必须同步登记进 INTENTIONAL_DIFF；反向（登记了却留着覆盖）
    同样错。两个动作只做其一，交付核对就会报出与原因无关的红。
    """
    both = P.OVERRIDE_FILES & P.INTENTIONAL_DIFF
    assert not both, f"路径既被覆盖为 pre-share 版又登记为有意差异：{sorted(both)}"


def test_the_two_oracle_comparison_faces_are_disjoint() -> None:
    """ORACLE_ONLY_ALLOWED 是"oracle 有、T' 无"，INTENTIONAL_DIFF 是"两侧都有、内容不同"。

    同一路径不可能同时属于两者，交集非空必是记账错误。
    """
    both = P.ORACLE_ONLY_ALLOWED & P.INTENTIONAL_DIFF
    assert not both, f"路径同时登记为「T' 无」与「T' 有」：{sorted(both)}"


def test_mainline_deleted_is_disjoint_from_other_faces() -> None:
    """MAINLINE_DELETED 是"oracle 有、主线已删"——与另三面的语义互斥。

    它与 ORACLE_ONLY_ALLOWED 都描述"T' 无"，区别只在原因（主动排除 vs 主线删除）；
    同一路径两边都登记，A2 允许面就成了两套说辞。与 INTENTIONAL_DIFF（两侧都有）
    或 EXCLUDE_FILES（存在但不放行）并列则更直接是自相矛盾。
    """
    for face_name in ("ORACLE_ONLY_ALLOWED", "INTENTIONAL_DIFF", "EXCLUDE_FILES"):
        both = P.MAINLINE_DELETED & _paths_of(face_name)
        assert not both, f"路径同时登记为「主线已删除」与 {face_name}：{sorted(both)}"


def test_mainline_deleted_paths_are_truly_absent_from_index() -> None:
    """MAINLINE_DELETED 的语义是"oracle 有、主线已无"——条目必须真的不在 git 索引里。

    这条是 #41 AC「"已删除"与"排除"机器可辨」的另一半：
    EXCLUDE_FILES 的条目被 test_ledger_entries_point_at_existing_paths 锁"必须在索引里"，
    而这里锁"必须不在"——一个路径不可能同时满足两者，两个面由此不会互相冒充。
    若某条目其实还在索引里（删除被回滚、改名后旧路径复活），属误录，
    应改登 INTENTIONAL_DIFF 或 EXCLUDE_FILES。
    """
    tracked = _tracked_paths()
    still_tracked = sorted(path for path in P.MAINLINE_DELETED if path in tracked)
    assert not still_tracked, (
        f"MAINLINE_DELETED 指向 git 索引里仍存在的路径（并未删除？应改登正确面）：{still_tracked}"
    )


def test_secrets_baseline_is_not_overridden_or_excluded() -> None:
    """`.secrets.baseline` 必须留给构建器在 T' 内容上重生成（2026-09-29 #41 实测）。

    取任何现成副本都是错的：pre-share 副本对分叉后内容缺项；主线副本的 finding 哈希
    与交付侧 token 改写后的文本对不上（实测 4 处），交付仓 CI 的 `--check` 开盒即红。
    排除它同理——CI 会以 exit 2 判红。build_delivery_tree 已对这两种情形 fail-closed，
    这里在策略层再拦一道（改清单的人不该等到构建跑完才发现）。
    """
    assert ".secrets.baseline" not in P.OVERRIDE_FILES
    assert not is_excluded(".secrets.baseline")


def test_exceptions_still_correspond_to_a_real_exclusion() -> None:
    """EXCLUDE_FILE_EXCEPTIONS 只在路径确实被 EXCLUDE_DIRS 命中时才有意义。

    若目录不再被排除（例如 review/ 从 EXCLUDE_DIRS 摘掉），放行条目就成了无主例外；
    它还会反向掩盖该路径此后被 EXCLUDE_FILES 精确排除的意图（例外优先于一切排除）。
    """
    for path in sorted(P.EXCLUDE_FILE_EXCEPTIONS):
        hit_by_dir = any(path == d or path.startswith(d + "/") for d in P.EXCLUDE_DIRS)
        assert hit_by_dir, f"例外放行 {path} 已不对应任何 EXCLUDE_DIRS 条目，属失效记录"
        assert path not in P.EXCLUDE_FILES, (
            f"{path} 被 EXCLUDE_FILES 精确排除，例外放行掩盖了该意图"
        )


@functools.lru_cache(maxsize=1)
def _tracked_paths() -> frozenset[str]:
    """一次签出能拿到的路径全集 = git 索引。

    判据为什么必须是索引而不是 `Path.exists()`：构建器只按 git 树遍历
    （`build_delivery_tree.ls_tree` / `blob`），从不看工作树。本机那些
    **被 .gitignore 排除的残留文件**会让 `.exists()` 判绿，而它们在任何构建源里
    都不存在 —— 2026-09-18 CI 实测正是这样红出来的（`replacements.txt`、
    `故障单列表.xlsx` 本机有、fresh checkout 无）。

    必须走 `-z`：git 默认 `core.quotePath=true` 会把非 ASCII 路径转义成
    `"docs/\\347\\240\\224..."`，与清单原文对不上，会把已跟踪的路径误判成死账。
    """
    raw = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    ).stdout
    return frozenset(entry for entry in raw.decode("utf-8").split("\0") if entry)


@pytest.mark.parametrize(
    "face_name",
    ("MUST_INCLUDE", "REINSTATE_FILES", "INTENTIONAL_DIFF", "EXCLUDE_FILES"),
)
def test_ledger_entries_point_at_existing_paths(face_name: str) -> None:
    """清单按路径记账；主线改名/删除后条目会静默失效。

    失效表现：verify_delivery 不再报该路径（它已两侧都不在），于是清单"变干净了"，
    而实际是账本指着一个不存在的文件。构建不会报错，因为它按源树遍历、清单只是查表。

    三个面不在此列：OVERRIDE_FILES 允许主线上没有该文件（`githooks/pre-commit`
    正是交付专属，构建有专门的补漏循环取 pre-share 版），ORACLE_ONLY_ALLOWED 记的
    本就是"oracle 有而主线可能根本没有"的路径，MAINLINE_DELETED 更彻底——它记的
    就是主线已删除的路径，由 test_mainline_deleted_paths_are_truly_absent_from_index
    反向锁住"必须不在索引里"。
    """
    tracked = _tracked_paths()
    missing = sorted(path for path in _paths_of(face_name) if path not in tracked)
    assert not missing, (
        f"{face_name} 指向 git 索引里没有的路径（已改名或删除？还是本就被 .gitignore "
        f"排除、任何构建源都拿不到？请同步清单）：{missing}"
    )
