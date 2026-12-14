"""`scripts/check_delphi_local_models.py` 的行为锁。

## 这个测试防的病灶

2026-10-03（国庆期间）实测事故：Delphi 评审的 architecture 席位配成
`b-claude-4.8-opus`、feasibility 配成 `gpt-5.5`，78 次调用打穿 100 元/天配额，
全平台无模型可用。

**为什么 DSH 侧的白名单拦不住**：Delphi 走 `delphi-external-review.cjs` 直连
`{base_url}/v1/chat/completions`，把配置里的 `model` **原样**发出，实测该脚本内
零白名单校验。DSH 的模型面（用户已清理到 141 个、海外族 0）只约束 DSH 自己的
agent 调用，对这条直连路径无效。

所以本模块锁的是"**配置文件里出现非本地模型必须判红**"这条可判假的契约，
外加 2026-11-02 起的"**项目配置三席必须精确等于三个本地模型**"。
这里的每一条断言都能在改坏检查脚本时当场变红，不依赖任何本机状态。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_delphi_local_models.py"


def _load_module() -> Any:
    """按路径加载脚本模块（`scripts/` 不是包，不能直接 import）。"""
    spec = importlib.util.spec_from_file_location("check_delphi_local_models", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def checker() -> Any:
    return _load_module()


def _write_profile_config(path: Path, models: dict[str, str]) -> Path:
    """写一份 profile 形状的配置（`delphi-external-review.cjs` 读的形状）。"""
    payload = {
        "active_profile": "default",
        "profiles": {
            "default": {
                "providers": {
                    "example_platform": {
                        "base_url": "https://llm-gateway.example.com",
                        "api_key": "${EXAMPLE_PLATFORM_API_KEY}",
                    }
                },
                "experts": {
                    seat: {"provider": "example_platform", "model": model}
                    for seat, model in models.items()
                },
            }
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _write_flat_config(path: Path, models: dict[str, str]) -> Path:
    """写一份扁平形状的配置（`delphi-run.ps1` 读的形状）。"""
    payload = {
        "provider": "example_platform",
        "providers": {
            "example_platform": {
                "base_url": "https://llm-gateway.example.com",
                "api_key": "${EXAMPLE_PLATFORM_API_KEY}",
            }
        },
        "experts": {
            seat: {"id": f"Expert {seat}", "model": model} for seat, model in models.items()
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


LOCAL_THREE = {
    "architecture": "local-qwen3.8-flash",
    "technical": "local-deepseek-v4-flash",
    "feasibility": "local-qwen3.8-27b",
}


class TestLocalModelsPass:
    """三个本地席位必须放行——否则这个检查会挡住正常使用而被绕过。"""

    def test_profile_shape_all_local_passes(self, checker: Any, tmp_path: Path) -> None:
        cfg = _write_profile_config(tmp_path / ".delphi-config.json", LOCAL_THREE)
        ok, lines = checker.check_config(cfg)
        assert ok is True, "\n".join(lines)

    def test_flat_shape_all_local_passes(self, checker: Any, tmp_path: Path) -> None:
        """扁平形状也要认——同机实测两种形状并存，漏一种就漏一个入口。"""
        cfg = _write_flat_config(tmp_path / ".delphi-config.json", LOCAL_THREE)
        ok, lines = checker.check_config(cfg)
        assert ok is True, "\n".join(lines)

    def test_absent_config_is_not_a_failure(self, checker: Any, tmp_path: Path) -> None:
        """任意可选路径不存在是合法状态（项目配置的"必须存在"由 main 判红）。"""
        ok, lines = checker.check_config(tmp_path / "nope.json")
        assert ok is True, "\n".join(lines)
        assert "不存在" in "\n".join(lines)


class TestOverseasModelsBlock:
    """海外贵模型族必须判红——这是本检查存在的**全部理由**。

    ⚠️ 2026-10-27 用户裁定把席位从"固定本地"改成"固定云端"，判据相应从
    "禁止一切非本地"改成"**禁止海外贵模型族**、放行国内 `s-*` 云端与本地 `local-*`"。
    下面这些用例抓的始终是 2026-10-03 那次打穿配额的那一类，不受口径变更影响。
    """

    def test_accident_config_is_blocked(self, checker: Any, tmp_path: Path) -> None:
        """复现 2026-10-03 真实事故配置：Claude Opus + GPT-5.5。"""
        cfg = _write_profile_config(
            tmp_path / ".delphi-config.json",
            {
                "architecture": "b-claude-4.8-opus",
                "technical": "g-deepseek-v4-pro",
                "feasibility": "gpt-5.5",
            },
        )
        ok, lines = checker.check_config(cfg)
        report = "\n".join(lines)
        assert ok is False, "10-03 的事故配置必须判红"
        assert "b-claude-4.8-opus" in report, "报告要点名肇事模型"
        assert "gpt-5.5" in report

    def test_cloud_pro_with_allowed_siblings_still_blocks(
        self, checker: Any, tmp_path: Path
    ) -> None:
        """两个合法 + 一个 `g-` 云端 pro：**不能**因为"多数合法"就放行。

        `g-deepseek-v4-pro` 是最容易被误认为"反正也是 deepseek"的一个——
        它既不是 `s-`（国内标准云端档）也不是 `local-`，属未知命名形态 ⇒ default deny。
        """
        cfg = _write_profile_config(
            tmp_path / ".delphi-config.json",
            {
                "architecture": "s-deepseek-v4-flash",
                "technical": "s-qwen3.8-flash",
                "feasibility": "g-deepseek-v4-pro",
            },
        )
        ok, lines = checker.check_config(cfg)
        assert ok is False, "\n".join(lines)
        assert "g-deepseek-v4-pro" in "\n".join(lines)

    @pytest.mark.parametrize(
        "model",
        [
            "b-claude-4.8-opus",
            "claude-4.6-sonnet",
            "gpt-5.5",
            "gpt-6-astra",  # 2026-10-16 实测网关新上，名字不含 gpt-4/gpt-5
            "b-claude-5-fable",
            "gemini-3.1-pro",
            "grok-4.7",
            "o3-mini",
            "g-deepseek-v4-pro",  # 云端 pro，但不在 s- 允许带内
            "g-qwen3.7-plus",
            "doubao-seed-2.0-pro",  # 前缀不在允许带内 ⇒ default deny
        ],
    )
    def test_known_expensive_families_blocked(
        self, checker: Any, tmp_path: Path, model: str
    ) -> None:
        """逐族锁：含黑名单抓不到的 `gpt-6-astra` / `b-claude-5-fable`。

        这两条正是"为什么还必须保留允许带"的证据——它们的名字里
        没有 `gpt-4`/`gpt-5`，纯命名形态判断之外要有族正则兜住。
        """
        cfg = _write_profile_config(
            tmp_path / ".delphi-config.json", {**LOCAL_THREE, "technical": model}
        )
        ok, _lines = checker.check_config(cfg)
        assert ok is False, f"{model} 必须判红"

    @pytest.mark.parametrize(
        "model",
        [
            "s-deepseek-v4-flash",
            "s-qwen3.8-flash",
            "s-qwen3.8-27b",
            "local-deepseek-v4-flash",
            "local-qwen3.8-27b",
        ],
    )
    def test_domestic_cloud_and_local_both_allowed(
        self, checker: Any, tmp_path: Path, model: str
    ) -> None:
        """2026-10-27 口径：国内 `s-*` 云端与 `local-*` 都放行。

        这条锁住"用户裁定固定云端"这件事真的生效了——否则脚本会继续把所有
        `s-*` 判红，而用户明确要求用它们。
        """
        cfg = _write_profile_config(
            tmp_path / ".delphi-config.json", {**LOCAL_THREE, "technical": model}
        )
        ok, lines = checker.check_config(cfg)
        assert ok is True, f"{model} 应放行：\n" + "\n".join(lines)

    def test_overseas_is_checked_before_allow_band(self, checker: Any, tmp_path: Path) -> None:
        """海外判定优先于允许带判定 —— 报错理由必须点出成本风险，不能是含糊的"未知形态"。

        构造一个同时"看起来像 s- 前缀、又命中海外族正则"的值来验证顺序；
        现实中不会出现，但它锁住 `_is_allowed` 里两道判断的先后关系。
        """
        assert checker._is_overseas("s-claude-proxy") is True
        assert checker._is_allowed("s-claude-proxy") is False

    def test_malformed_json_blocks(self, checker: Any, tmp_path: Path) -> None:
        """解析不了 ⇒ 无法证明安全 ⇒ fail-closed（不给"读不动就跳过"的口子）。"""
        cfg = tmp_path / ".delphi-config.json"
        cfg.write_text("{ this is not json", encoding="utf-8")
        ok, _lines = checker.check_config(cfg)
        assert ok is False

    def test_missing_seats_blocks(self, checker: Any, tmp_path: Path) -> None:
        """一个席位都没有 ⇒ 判红，而不是静默放行。"""
        cfg = tmp_path / ".delphi-config.json"
        cfg.write_text(json.dumps({"active_profile": "x", "profiles": {}}), encoding="utf-8")
        ok, _lines = checker.check_config(cfg)
        assert ok is False


class TestGlobalConfigIsAllowed:
    """机器级配置只做安全网：存在时不得含海外贵模型。

    2026-11-02 起本项目的事实源是仓库根 `.delphi-config.json`（见
    `TestProjectConfigIsPinned`）；机器级那份不再决定本仓库的 external 席位。

    ⚠️ 这条读的是**宿主** `~/.config/xp-gate/.delphi-config.json`，属于本机状态，
    不是本仓库的事实。本机那份不在允许带内时，本仓库的代码与配置**都没有缺陷**
    ——应当 skip 并把实测值打出来，而不是把整个套件判红（跨机/换 agent 时它必然
    红，且无法通过改本仓库修好）。

    但"skip 掉宿主那条"不能变成"这段代码没人测"（Delphi 走查 AR-04）：
    `GLOBAL_CONFIG` 的解析、`check_config` 对它的判定、以及"不在允许带内"这个分支，
    都由下面的 `TestGlobalConfigPathCoverage` 用**注入的临时 HOME** 覆盖，
    不依赖也不污染真实宿主文件。
    """

    def test_global_delphi_config_all_allowed(self, checker: Any) -> None:
        cfg = checker.GLOBAL_CONFIG
        if not cfg.exists():
            pytest.skip("本机无全局 .delphi-config.json（属本机文件，未纳入版本库）")
        ok, lines = checker.check_config(cfg)
        if not ok:
            pytest.skip(
                "本机全局 Delphi 配置超出允许带（属宿主状态，不是本仓库缺陷；"
                "项目自身席位见 TestProjectConfigIsPinned）：\n" + "\n".join(lines)
            )


class TestGlobalConfigPathCoverage:
    """用注入的临时 HOME 覆盖宿主配置路径的完整行为（AR-04）。

    这些用例**不读真实宿主文件**：`monkeypatch.setenv("HOME", tmp)` 之后重新加载
    脚本模块，`GLOBAL_CONFIG` 就在临时家目录里算出来。因此换机、换 agent、
    宿主配置被改坏都不会影响它们；同时它们真的走了"路径解析 → 读文件 → 判定"全链路。
    """

    def test_global_config_path_follows_home(self, tmp_path: Path, monkeypatch: Any) -> None:
        """GLOBAL_CONFIG 必须由 HOME 推导，而不是硬编码某台机器的绝对路径。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        module = _load_module()
        expected = tmp_path / ".config" / "xp-gate" / ".delphi-config.json"
        # 写成 expected == actual：ruff 的 SIM300 会把 `CONST == 表达式` 当成
        # "Yoda condition"（常量在左），而这里左侧恰是模块级的常量名。
        assert expected == module.GLOBAL_CONFIG

    def test_allowed_seats_pass_in_global_path(self, tmp_path: Path, monkeypatch: Any) -> None:
        """临时 HOME 下放一份全在允许带内的配置 ⇒ check_config 判绿。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        module = _load_module()
        cfg = module.GLOBAL_CONFIG
        cfg.parent.mkdir(parents=True, exist_ok=True)
        _write_profile_config(
            cfg, {"architecture": "local-a", "technical": "local-b", "feasibility": "local-c"}
        )
        ok, lines = module.check_config(cfg)
        assert ok is True, "\n".join(lines)

    def test_disallowed_seats_fail_in_global_path(self, tmp_path: Path, monkeypatch: Any) -> None:
        """同一路径下放一份含海外贵模型的配置 ⇒ 必须判红，且点名那个席位。

        这条锁住的是"安全网真的会拦"：上面那个测试被 skip 时，这个分支仍被覆盖。
        """
        monkeypatch.setenv("HOME", str(tmp_path))
        module = _load_module()
        cfg = module.GLOBAL_CONFIG
        cfg.parent.mkdir(parents=True, exist_ok=True)
        _write_profile_config(
            cfg,
            {
                "architecture": "local-a",
                "technical": "gpt-5.5",
                "feasibility": "local-c",
            },
        )
        ok, lines = module.check_config(cfg)
        assert ok is False, "含海外贵模型的全局配置必须判红"
        assert any("gpt-5.5" in line for line in lines), "\n".join(lines)

    def test_global_seats_are_distinct(self, checker: Any) -> None:
        """三个席位必须互异 —— 实测网关对同模型同请求会返回同答案（Gate MW 的不变量）。"""
        cfg = checker.GLOBAL_CONFIG
        if not cfg.exists():
            pytest.skip("本机无全局 .delphi-config.json")
        raw = json.loads(cfg.read_text(encoding="utf-8"))
        _shape, seats = checker._pick_seats(raw)
        models = [m for _s, m in seats]
        assert len(models) == len(set(models)), f"席位模型重复：{models}"


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[2] / ".delphi-config.json").is_file(),
    reason=(
        ".delphi-config.json 是本地席位配置（含本机网关指向），不随公开仓分发；"
        "公开仓用 .delphi-config.json.example，本组逐席精确比对因此跳过"
    ),
)
class TestProjectConfigIsPinned:
    """项目配置必须**逐席精确等于**三个本地模型（2026-11-02 用户要求）。

    "在允许带内"不够：允许带会放行其他 `local-*` 与 `s-*` 云端，而用户要的是
    "在开发环境里固定使用这三个本地模型"。这里锁住"换回别的合法型号也判红"。
    """

    def test_project_config_exists(self, checker: Any) -> None:
        assert checker.PROJECT_CONFIG.exists(), (
            f"缺少 {checker.PROJECT_CONFIG}。项目级配置必须入库，否则换机/被改写后席位会静默漂移。"
        )

    def test_project_config_matches_required_seats(self, checker: Any) -> None:
        raw = json.loads(checker.PROJECT_CONFIG.read_text(encoding="utf-8"))
        _shape, seats = checker._pick_seats(raw)
        assert dict(seats) == checker.REQUIRED_SEAT_MODELS, (
            f"项目席位 {dict(seats)} 与固定值 {checker.REQUIRED_SEAT_MODELS} 不一致"
        )

    def test_project_config_passes_exact_check(self, checker: Any) -> None:
        ok, lines = checker.check_config(checker.PROJECT_CONFIG, require_exact=True)
        assert ok is True, "\n".join(lines)

    def test_another_allowed_local_still_blocks(self, checker: Any, tmp_path: Path) -> None:
        """换成另一个允许带内的 `local-*` 也必须判红——这就是"固定"的含义。

        基线取 `REQUIRED_SEAT_MODELS` 而不是历史本地三席：基线偏离固定值时三席全不符，
        用例就退化成"随便改点什么都会红"，不再证明**单席漂移**能被抓到。
        """
        models = {**checker.REQUIRED_SEAT_MODELS, "technical": "local-qwen3.5-122b-a10b"}
        cfg = _write_profile_config(tmp_path / ".delphi-config.json", models)
        ok, lines = checker.check_config(cfg, require_exact=True)
        report = "\n".join(lines)
        assert ok is False, report
        assert "local-qwen3.5-122b-a10b" in report
        assert "有 1 个席位" in report, f"只应有一席不符，实际报告：\n{report}"

    def test_domestic_cloud_still_blocks_in_project_config(
        self, checker: Any, tmp_path: Path
    ) -> None:
        """`s-*` 云端在允许带内，但不是本项目固定的那一席 ⇒ 判红。"""
        models = {**checker.REQUIRED_SEAT_MODELS, "technical": "s-qwen3.8-flash"}
        cfg = _write_profile_config(tmp_path / ".delphi-config.json", models)
        ok, lines = checker.check_config(cfg, require_exact=True)
        report = "\n".join(lines)
        assert ok is False, report
        assert "s-qwen3.8-flash" in report
        assert "有 1 个席位" in report, f"只应有一席不符，实际报告：\n{report}"

    def test_main_fails_when_project_config_missing(
        self, checker: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """默认入口找不到项目配置 ⇒ exit 1（不能"不存在就跳过"）。"""
        missing = tmp_path / "missing.json"
        monkeypatch.setattr(checker, "PROJECT_CONFIG", missing)
        monkeypatch.setattr(checker, "DEFAULT_CONFIGS", (missing,))
        monkeypatch.setattr(checker, "GLOBAL_CONFIG", tmp_path / "global.json")
        assert checker.main([]) == 1


class TestMainExitCodes:
    """CLI 退出码契约（CI/门禁按退出码判红，不解析输出）。"""

    def test_main_returns_zero_on_all_local(self, checker: Any, tmp_path: Path) -> None:
        cfg = _write_profile_config(tmp_path / ".delphi-config.json", LOCAL_THREE)
        assert checker.main(["--config", str(cfg)]) == 0

    def test_main_returns_one_on_overseas(self, checker: Any, tmp_path: Path) -> None:
        cfg = _write_profile_config(
            tmp_path / ".delphi-config.json", {**LOCAL_THREE, "architecture": "gpt-5.5"}
        )
        assert checker.main(["--config", str(cfg)]) == 1


class TestRunnerExecutableShape:
    """锁 2026-10-17 **第三次**外部改写事故：形状被改成 runner 执行不了的。

    ## 事故原貌

    `~/.config/xp-gate/.delphi-config.json` 被外部进程改写，`experts` 由**对象**
    变成**数组**。`delphi-external-review.cjs:157` 是
    `Object.entries(profile.experts || {})` —— 数组会让**下标**当 role，
    于是三次 Delphi 调用全部失败：
        [delphi-review] ERROR: Missing required expert role: architecture.

    ## 为什么"模型白名单"拦不住

    这次改写**没有**把模型换成海外（仍是本地）⇒ 只查模型会判绿，
    而评审其实一次都跑不起来。所以必须有独立的**形状**检查。
    """

    def _array_shaped(self, path: Path) -> Path:
        """复刻事故现场：experts 是数组，但模型全是本地。"""
        payload = {
            "active_profile": "default",
            "profiles": {
                "default": {
                    "providers": {
                        "example_platform": {
                            "base_url": "https://llm-gateway.example.com",
                            "api_key": "${EXAMPLE_PLATFORM_API_KEY}",
                        }
                    },
                    "experts": [
                        {"role": seat, "model": model, "provider": "example_platform"}
                        for seat, model in LOCAL_THREE.items()
                    ],
                }
            },
        }
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_array_experts_is_rejected_even_when_all_local(
        self, checker: Any, tmp_path: Path
    ) -> None:
        """模型全是本地但形状是数组 ⇒ **必须判红**（否则评审静默瘫痪）。"""
        cfg = self._array_shaped(tmp_path / ".delphi-config.json")
        ok, lines = checker.check_config(cfg)
        joined = "\n".join(lines)
        assert ok is False, "数组形状的 experts 必须判红：\n" + joined
        assert "Object.entries" in joined, "没有点出 runner 的真实实现原因"

    def test_main_exits_one_on_array_shape(self, checker: Any, tmp_path: Path) -> None:
        """退出码契约：形状不可执行 ⇒ exit 1。"""
        cfg = self._array_shaped(tmp_path / ".delphi-config.json")
        assert checker.main(["--config", str(cfg)]) == 1

    def test_shape_problem_reports_missing_seat(self, checker: Any) -> None:
        """缺必需席位也要被点名（runner 硬要求三个 role）。"""
        raw = {
            "active_profile": "default",
            "profiles": {
                "default": {
                    "experts": {"architecture": {"model": "local-qwen3.8-flash"}},
                }
            },
        }
        problem = checker._shape_problem(raw)
        assert problem is not None and "technical" in problem, f"没有点名缺失席位：{problem}"

    def test_shape_problem_none_for_valid_object(self, checker: Any) -> None:
        """正确形状不得误报。"""
        raw = {
            "active_profile": "default",
            "profiles": {
                "default": {
                    "experts": {seat: {"model": model} for seat, model in LOCAL_THREE.items()},
                }
            },
        }
        assert checker._shape_problem(raw) is None

    def test_shape_problem_none_for_valid_flat(self, checker: Any) -> None:
        """扁平形状同样不得误报（`delphi-run.ps1` 用它）。"""
        raw = {"experts": {seat: {"model": model} for seat, model in LOCAL_THREE.items()}}
        assert checker._shape_problem(raw) is None


class TestNativeChannelGuard:
    """锁 2026-11-02 的"升级后复发"面（上游 xp-gate #711）。

    `channels: ["external"]` 只是偏好，不是物理关闭：实测
    `xp-gate delphi-setup --model` 不看它，会无条件把三个 native agent 写回。
    本仓库的硬约束是三席真实互异 ⇒ agent 文件只要存在就判红。

    所有用例都把 `GLOBAL_CONFIG` / `NATIVE_AGENT_DIRS` 指到 tmp_path，
    **不读调用者本机状态**（否则又是一条依赖环境的假门禁）。
    """

    @pytest.fixture
    def isolated(
        self, checker: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> dict[str, Path]:
        home_agents = tmp_path / "home-agents"
        project_agents = tmp_path / "project-agents"
        home_agents.mkdir()
        project_agents.mkdir()
        global_cfg = tmp_path / "global" / ".delphi-config.json"
        monkeypatch.setattr(checker, "GLOBAL_CONFIG", global_cfg)
        monkeypatch.setattr(checker, "NATIVE_AGENT_DIRS", (home_agents, project_agents))
        return {
            "home_agents": home_agents,
            "project_agents": project_agents,
            "global": global_cfg,
        }

    @staticmethod
    def _write_config(path: Path, payload: object) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_external_only_without_agents_passes(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        self._write_config(isolated["global"], {"channels": ["external"]})
        ok, lines = checker.check_native_channel()
        assert ok is True, "\n".join(lines)
        assert "已关闭" in "\n".join(lines)

    def test_native_agents_block_even_with_external_preference(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        """偏好是 external 也必须判红：delphi-setup 写回的文件会让 native 复活。"""
        self._write_config(isolated["global"], {"channels": ["external"]})
        agent = isolated["home_agents"] / "delphi-architecture.md"
        agent.write_text("# stub\n", encoding="utf-8")
        ok, lines = checker.check_native_channel()
        joined = "\n".join(lines)
        assert ok is False, joined
        assert str(agent) in joined, "没有点名残留的 agent 文件"
        assert "--uninstall" in joined, "没有给出移除命令"

    def test_project_scope_agents_also_block(self, checker: Any, isolated: dict[str, Path]) -> None:
        """项目级 `.qoder/agents` 同样能让 native 可派发（#414 的项目作用域）。"""
        self._write_config(isolated["global"], {"channels": ["external"]})
        (isolated["project_agents"] / "delphi-technical.md").write_text(
            "# stub\n", encoding="utf-8"
        )
        ok, _lines = checker.check_native_channel()
        assert ok is False

    def test_agents_without_preference_block_and_name_channels(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        (isolated["home_agents"] / "delphi-feasibility.md").write_text("# stub\n", encoding="utf-8")
        ok, lines = checker.check_native_channel()
        joined = "\n".join(lines)
        assert ok is False
        assert "channels" in joined and "未配置" in joined

    def test_no_agents_without_preference_only_warns(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        """无 agent 时 native 物理不可用 ⇒ 不判红（否则没有机器级配置的 CI 恒红）。"""
        ok, lines = checker.check_native_channel()
        joined = "\n".join(lines)
        assert ok is True, joined
        assert "xp-gate init" in joined

    def test_channel_only_global_passes_safety_net(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        """`{"channels": ["external"]}` 是 xp-gate 文档里的合法机器级形态，不得判红。"""
        self._write_config(isolated["global"], {"channels": ["external"]})
        assert checker._check_global_safety_net() is True

    def test_fix_writes_external_only_and_preserves_fields(
        self, checker: Any, isolated: dict[str, Path]
    ) -> None:
        self._write_config(
            isolated["global"], {"active_profile": "keep-me", "channels": ["native"]}
        )
        assert checker._apply_fix() is True
        raw = json.loads(isolated["global"].read_text(encoding="utf-8"))
        assert raw["channels"] == ["external"]
        assert raw["active_profile"] == "keep-me", "重写配置时丢了其他字段"

    def test_fix_creates_missing_config(self, checker: Any, isolated: dict[str, Path]) -> None:
        assert checker._apply_fix() is True
        raw = json.loads(isolated["global"].read_text(encoding="utf-8"))
        assert raw == {"channels": ["external"]}

    def test_fix_refuses_unparseable_config(self, checker: Any, isolated: dict[str, Path]) -> None:
        """读不动的配置不能覆盖（fail-closed）：否则一次 --fix 会抹掉用户配置。"""
        isolated["global"].parent.mkdir(parents=True, exist_ok=True)
        isolated["global"].write_text("{ not json", encoding="utf-8")
        assert checker._apply_fix() is False
        assert isolated["global"].read_text(encoding="utf-8") == "{ not json"

    def test_main_fix_then_passes(
        self,
        checker: Any,
        isolated: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        # 项目席位固定值随用户裁定变化，这里跟随 checker 常量而不是再写一份。
        project = _write_profile_config(
            tmp_path / "project.json", dict(checker.REQUIRED_SEAT_MODELS)
        )
        monkeypatch.setattr(checker, "PROJECT_CONFIG", project)
        monkeypatch.setattr(checker, "DEFAULT_CONFIGS", (project,))
        assert checker.main(["--fix"]) == 0
        raw = json.loads(isolated["global"].read_text(encoding="utf-8"))
        assert raw["channels"] == ["external"]

    def test_main_blocks_on_leftover_agent_even_after_fix(
        self,
        checker: Any,
        isolated: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        project = _write_profile_config(
            tmp_path / "project.json", dict(checker.REQUIRED_SEAT_MODELS)
        )
        monkeypatch.setattr(checker, "PROJECT_CONFIG", project)
        monkeypatch.setattr(checker, "DEFAULT_CONFIGS", (project,))
        (isolated["home_agents"] / "delphi-architecture.md").write_text(
            "# stub\n", encoding="utf-8"
        )
        assert checker.main(["--fix"]) == 1
