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
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import delivery_policy as P  # noqa: E402
from scripts.build_delivery_tree import _matches_pattern, is_excluded  # noqa: E402
from tests.knowledge.conftest import HAS_TRACKED_STANDARDS  # noqa: E402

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


def _hit_by_exclusion_rule(path: str) -> bool:
    """该路径是否被目录规则或文件名模式命中（不查 EXCLUDE_FILES 精确面）。"""
    if any(path == d or path.startswith(d + "/") for d in P.EXCLUDE_DIRS):
        return True
    return any(_matches_pattern(path, pat) for pat in P.EXCLUDE_PATTERNS)


def test_exceptions_still_correspond_to_a_real_exclusion() -> None:
    """EXCLUDE_FILE_EXCEPTIONS 只在路径确实被某条排除规则命中时才有意义。

    命中面不止目录：`*.db` 这类防御性**文件名模式**同样会吞掉已入库的合成样本
    （#78 的 `sample_data/cache.db` 就是被它挡住而出不了交付包的）。若模式从清单里
    移除，放行条目就成了无主例外；它还会反向掩盖该路径此后被 EXCLUDE_FILES 精确
    排除的意图（例外优先于一切排除）。
    """
    for path in sorted(P.EXCLUDE_FILE_EXCEPTIONS):
        assert _hit_by_exclusion_rule(path), (
            f"例外放行 {path} 已不对应任何排除规则（目录或通配），属失效记录"
        )
        assert path not in P.EXCLUDE_FILES, (
            f"{path} 被 EXCLUDE_FILES 精确排除，例外放行掩盖了该意图"
        )


def test_sample_data_tracked_files_are_delivered() -> None:
    """`sample_data/` 的已跟踪文件全量随包（#78）。

    阻断面：`*.db` 这类防御性模式会把合成 fixture 一起吞掉，而 A1/A2 都看不见
    "T' 里少了某个没人盯着的文件"——症状是发布分支 fresh checkout 后离线冒烟固定红
    （`TestOfflineSmokeFixture` 依赖 `sample_data/cache.db`）。这里把整个目录变成
    "只要在 git 索引里，就必须进交付树"，新的合成样本不用逐条登记。
    """
    excluded = sorted(
        path for path in _tracked_paths() if path.startswith("sample_data/") and is_excluded(path)
    )
    assert not excluded, f"sample_data/ 下已跟踪文件被排除面吞掉：{excluded}"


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


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=(
        "交付清单引用规范库（公司资产）。公开仓里这些路径按设计不在索引中，"
        '"清单条目是否指向存在文件"这个问题不适用；内部仓会执行本用例。'
    ),
)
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


def test_ticket_map_values_keep_digit_width_of_their_keys() -> None:
    """合成号与被替换的真实号**位数必须一致**。

    实测形态：`1757372`（task_id，7 位字段）→ `9000016`，而 8 位号 → 8 位合成号。
    位数一变，交付物里的字段宽度/列对齐与 oracle 就不一致（A1 会报 blob 不等，
    但那已是构建产物层面；改表时先在这里被拦）。
    """
    bad = sorted(f"{k}→{v}" for k, v in P.TICKET_MAP.items() if len(k) != len(v))
    assert not bad, f"TICKET_MAP 键值位数不等（改写会改变字段宽度）：{bad}"


def _prefix_shadowed(keys: set[str]) -> list[str]:
    """互为前缀的键对（拆出只为把 CCN 压到门禁阈值以内）。"""
    return sorted(f"{a} 是 {b} 的前缀" for a in keys for b in keys if a != b and b.startswith(a))


def _self_mapped(keys: set[str]) -> list[str]:
    return sorted(v for v in set(P.TICKET_MAP.values()) if v in keys)


def test_ticket_map_keys_are_prefix_free_and_not_self_mapped() -> None:
    """键之间不得互为前缀，任何合成号也不得再被映射。

    构建器把键拼成一条 `(?<![0-9])(?:k1|k2|...)(?![0-9])`（`build_delivery_tree.py`
    按长度降序排）——"A 是 B 前缀"在定宽号段里不可能，但 8 位与 7 位混排后可以，
    届时匹配顺序会决定改写结果，同一段文本在不同表序下产出不同交付物。
    合成号若成了键（把 `90000016` 再映射一次）则是自我改写，多半是抄错列。
    """
    keys = set(P.TICKET_MAP)
    assert not _prefix_shadowed(keys), (
        f"TICKET_MAP 键互为前缀（改写不确定）：{_prefix_shadowed(keys)}"
    )
    assert not _self_mapped(keys), f"合成号同时是映射键（自我改写？）：{_self_mapped(keys)}"


def test_shared_synthetic_slots_are_declared() -> None:
    """一个合成槽被多个真实号共用 ⇒ 必须显式声明（逆向映射不唯一是有意为之）。

    槽位是手工分配的，无声明的"撞号"会让两张不同的单在交付物里长得一样，
    事后无法从交付侧发现（2026-10-06 走查批 E 的 F2）。声明的意义在于：新增共用
    必须同时在值旁写出与 oracle 一致的依据，否则判红。
    """
    used: dict[str, list[str]] = {}
    for real, synthetic in P.TICKET_MAP.items():
        used.setdefault(synthetic, []).append(real)
    shared = {s for s, reals in used.items() if len(reals) > 1}
    assert shared == set(P.SHARED_SYNTHETIC_SLOTS), (
        f"实际共用槽 {sorted(shared)} 与声明 {sorted(P.SHARED_SYNTHETIC_SLOTS)} 不符"
        "（新增共用须注明 oracle 依据；撤销共用须同步删声明）"
    )


def test_unscanned_ticket_keys_are_declared() -> None:
    """残扫正则盖不到的键必须逐条登记——那部分映射**没有 fail-closed 兜底**。

    `scan_unknown_tickets` 与残扫都按 `RESIDUAL_PATTERNS["真实单号"]`（`11[0-9]{6}`）
    找号，于是非 11 前缀的键（8 位需求号、明细 URL 的 urId、7 位 task_id）若漏登进
    `TICKET_MAP`，交付物里就会原样带着真实号而无人报错。本判据按**正则现算**集合，
    所以把口径放宽后声明表会"该缩就缩"（不一致即红），不会变成第二份会腐烂的真相。
    """
    rx = dict(P.RESIDUAL_PATTERNS)["真实单号"]
    unscanned = {k for k in P.TICKET_MAP if not re.search(rx, k)}
    assert unscanned == set(P.TICKET_KEYS_UNSCANNED), (
        f"残扫盖不到的键实测 {sorted(unscanned)}，声明 {sorted(P.TICKET_KEYS_UNSCANNED)} 不符"
        "（漏登的真实号不会有任何报警，只能靠这条声明显式化）"
    )


# ---------------------------------------------------------------------------
# 携带面与残扫豁免（2026-10-25，D-R3）：参赛材料 8 份原样保留。
#
# 这一组判据的共同目的：**让"豁免"这件事不能被悄悄扩大**。
# 豁免清单是全仓唯一的"已知敏感词可以留下"的口子，没有锁的话，
# 下次有人往里加一条就能让任意文件通过残扫，而构建器照样报绿。
# ---------------------------------------------------------------------------


def _excluded_carried() -> list[str]:
    return sorted(p for p in P.CARRIED_FROM_REMOTE if is_excluded(p))


def _renamed_carried() -> list[str]:
    """会被 RENAME_DIRS 改写路径的携带文件（拆分只为压低本函数的 CCN）。"""
    return sorted(p for p in P.CARRIED_FROM_REMOTE if _is_renamed(p))


def _is_renamed(path: str) -> bool:
    return any(path.startswith(src) for src, _ in P.RENAME_DIRS)


def test_carried_files_are_not_excluded_or_renamed() -> None:
    """携带面里的路径必须原样出现（不被排除规则吞掉、不被改名规则搬走）。

    携带的语义是"这个路径在已发布的交付仓里就是这个路径"。若它同时命中排除面，
    构建器会先跳过主循环再原样补上，看似能出包，但两条账本互相矛盾（同一条路径
    既"排除"又"携带"），下次改动时无法判断意图 ⇒ 直接判红。
    """
    assert not _excluded_carried(), f"携带面路径被排除规则命中：{_excluded_carried()}"
    assert not _renamed_carried(), f"携带面路径会被改名规则改写：{_renamed_carried()}"


def test_carried_paths_all_have_docs_prefix() -> None:
    """当前携带面全部是 docs/ 前缀的参赛材料；新增其它前缀须同步审视裁定。

    写成"前缀白名单"而不是"必须恰好 8 条"：条数会随参赛材料增删而变，
    写死条数就是埋一条会腐烂的事实源（issue #41 的教训）。
    """
    bad = sorted(p for p in P.CARRIED_FROM_REMOTE if not p.startswith("docs/"))
    assert not bad, f"携带面出现 docs/ 之外的路径（需重新审视裁定与残扫豁免）：{bad}"


def test_residual_allowlist_targets_are_carried_or_known() -> None:
    """残扫豁免只能作用于"已知会被构建器处理"的路径，不能凭空豁免一个不存在的文件。

    判据：豁免路径 ∈ 携带面 ∪ MUST_INCLUDE ∪ OVERRIDE_FILES ∪ REINSTATE_FILES，
    或它本身在主仓 git 索引里（如 sanitize_output.py 那两条）。
    目的：防止把豁免挂到一个拼错的路径上——那样豁免默默不生效，而下一个真正
    命中敏感词的文件照样报红，排查时看不出原因。
    """
    allow_paths = {p for p, _name, _vals in P.RESIDUAL_ALLOWLIST}
    build_faces = (
        set(P.CARRIED_FROM_REMOTE)
        | set(P.MUST_INCLUDE)
        | set(P.OVERRIDE_FILES)
        | set(P.REINSTATE_FILES)
    )
    known = allow_paths & build_faces
    rest = allow_paths - known
    if rest:
        proc = subprocess.run(
            ["git", "ls-files", "--", *sorted(rest)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        tracked = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
        missing = sorted(rest - tracked)
        assert not missing, f"残扫豁免指向既不参与构建、也不在 git 索引里的路径：{missing}"


def test_residual_allowlist_values_are_nonempty_and_reach_patterns() -> None:
    """豁免三元组必须"有名有值"，且模式名必须是 RESIDUAL_PATTERNS 里真实存在的名字。

    空值集合等于没豁免（构建器那侧会照样报红，排查成本高）；
    模式名拼错则豁免永远匹配不上 —— 两种都只在交付构建时才暴露，所以在这里先判。
    """
    pattern_names = {name for name, _rx in P.RESIDUAL_PATTERNS}
    problems: list[str] = []
    for path, name, vals in P.RESIDUAL_ALLOWLIST:
        if name not in pattern_names:
            problems.append(f"{path}: 未知模式名 {name!r}")
        if not vals:
            problems.append(f"{path}: [{name}] 豁免值为空")
    assert not problems, f"残扫豁免条目不合法：{problems}"


def test_carried_files_must_be_disjoint_from_mainline_rename_targets() -> None:
    """携带面与改名规则的目标面不得重叠到"同一路径两个来源"。

    参赛材料的来源是 oracle（已脱敏），主线的 参赛材料/ 是未脱敏原文。
    若哪天 RENAME_DIRS 把主线的 参赛材料/ 也映射到 docs/参赛材料/，
    同一个路径就会有两个候选来源，谁赢取决于遍历顺序 —— 未脱敏的可能进包。
    本判据用"主线源路径经改名后是否等于某条携带路径"来判，命中即红。
    """
    swallowed: list[str] = []
    for src, dst in P.RENAME_DIRS:
        for carried in P.CARRIED_FROM_REMOTE:
            if not carried.startswith(dst):
                continue
            tail = carried[len(dst) :]
            main_candidate = src + tail
            # 主线若有这个路径，改名后会与携带路径撞车
            proc = subprocess.run(
                ["git", "cat-file", "-e", f"HEAD:{main_candidate}"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                swallowed.append(f"{main_candidate} → {carried}")
    assert not swallowed, f"主线路径改名后与携带面撞车（未脱敏版可能进包）：{swallowed}"
