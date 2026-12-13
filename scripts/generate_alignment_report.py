"""生成 test-alignment-report.json（#367 EVIDENCE-GATE）。

验证 specification.yaml 中每个 REQ-* 是否被 @test REQ-* 注解覆盖。
由于环境 npx/tsx 不可用，用 Python 确定性实现 alignment 检查。

#68 修复三点（sprint-20261009-01 CLOSE 实测 alignment_status=FAIL score=0.0 reqs=0）：
- REQ 抽取兼容结构化 YAML：requirements[].id 优先，`### REQ-*` markdown 标题兜底；
- 测试扫描范围从写死的 tests/ui 扩为全 tests/ 递归，spec 可用 test_scan_dirs 覆盖
  （相对仓库根的目录列表）——非 UI sprint（测试在 tests/cache、tests/analyzer、
  tests/report 等）不再落空；
- 扫描范围有 test_plan 可解析文件路径时**限定到它们**：实测全仓扫描会被其他
  sprint 留在 tests/ui 的同名 REQ-ID 注解假 PASS（#67 spec 的 REQ-1..4 撞上
  旧 UI sprint 的注解）——门禁宁可红也不能绿得没道理。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

ROOT = Path(__file__).parent.parent
SPEC = ROOT / ".sprint-state" / "specification.yaml"
DEFAULT_SCAN_ROOT = ROOT / "tests"
OUT = ROOT / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"

_REQ_ID = re.compile(r"REQ-[\w-]+")


def get_head_commit(root: Path = ROOT) -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            cwd=root,
            check=True,
        ).stdout.strip()
    except Exception:
        return "unknown"


def get_spec_hash(spec_path: Path) -> str:
    return hashlib.sha256(spec_path.read_bytes()).hexdigest()


def _load_spec_yaml(spec_content: str) -> dict | None:
    """解析 spec 的 YAML 结构；不合法或非映射返回 None（调用方走兜底）。"""
    try:
        import yaml
    except ImportError:  # pragma: no cover - 项目 venv 必有 PyYAML（见 CONTRIBUTING）
        return None
    try:
        data = yaml.safe_load(spec_content)
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _declared_ids(data: dict) -> list[str]:
    """`requirements[]` 里逐项的 id 字符串（跳过非 dict / 无 id 的项）。"""
    ids: list[str] = []
    for item in data["requirements"]:
        if isinstance(item, dict) and item.get("id"):
            ids.append(str(item["id"]))
    return ids


def _structured_reqs(data: dict | None) -> list[str] | None:
    """结构化 `requirements[].id` 面；无该结构返回 None（调用方走 markdown 兜底）。"""
    if data is None or not isinstance(data.get("requirements"), list):
        return None
    return [i for i in _declared_ids(data) if _REQ_ID.fullmatch(i)]


def extract_reqs(spec_content: str) -> list[str]:
    """提取 specification.yaml 中的 REQ 列表。

    优先结构化 YAML（requirements[].id，当前 sprint 模板的真实格式）；
    无该结构 / YAML 不可解析时兜底 `### REQ-*` markdown 标题（旧格式）。
    """
    structured = _structured_reqs(_load_spec_yaml(spec_content))
    if structured is not None:
        return structured
    return re.findall(r"### (REQ-[\w-]+)", spec_content)


def _declared_dirs(data: dict | None, root: Path) -> list[Path] | None:
    """spec 显式声明的扫描目录（相对 root）；未声明返回 None。"""
    declared = data.get("test_scan_dirs") if data is not None else None
    if isinstance(declared, list) and declared:
        return [root / str(d) for d in declared]
    return None


def _dict_keys(item: object) -> list[str]:
    """一个 test_plan 项贡献的路径字符串（dict 取其键，其余取字面值）。"""
    if isinstance(item, dict):
        return [str(k) for k in item]
    return [str(item)]


def _flatten(items: list[object]) -> list[str]:
    """列表形态的 test_plan：逐项展开成路径字符串。"""
    return [e for item in items for e in _dict_keys(item)]


def _plan_entries(tp: object) -> list[str]:
    """把 test_plan 的两种真实形态（单键 dict 列表 / dict）统一成"候选路径字符串"。"""
    if isinstance(tp, list):
        return _flatten(tp)
    return [str(k) for k in tp] if isinstance(tp, dict) else []


def _is_py(entry: str) -> bool:
    return entry.endswith(".py")


def _existing(paths: list[Path]) -> list[Path]:
    return [p for p in paths if p.is_file()]


def _plan_paths(data: dict | None, root: Path) -> list[Path]:
    """test_plan 里真实存在的 .py 文件路径。"""
    if data is None:
        return []
    entries = _plan_entries(data.get("test_plan"))
    return _existing([root / e for e in entries if _is_py(e)])


def resolve_scan_paths(spec_content: str, root: Path = ROOT) -> tuple[list[Path], str]:
    """测试扫描路径，优先级（防跨 sprint REQ-ID 撞车假 PASS，见模块 docstring）：

    1. spec 声明 test_scan_dirs（相对 root 的目录，显式意图最高）；
    2. spec 的 test_plan 里可解析的真实 .py 文件路径（本 sprint 的测试工件）；
    3. 兜底全 tests/ 递归（旧格式 spec 无结构化段时）。

    返回 (路径列表, 采用的来源说明)。
    """
    data = _load_spec_yaml(spec_content)
    declared = _declared_dirs(data, root)
    if declared is not None:
        return declared, "test_scan_dirs"
    planned = _plan_paths(data, root)
    if planned:
        return planned, "test_plan"
    return [root / "tests"], "default"


def _candidates(p: Path) -> Iterable[Path]:
    """单个扫描路径展开成候选文件（目录递归，文件直取，其余为空）。"""
    if p.is_dir():
        return p.rglob("*.py")
    if p.is_file() and p.suffix == ".py":
        return [p]
    return []


def collect_test_files(scan_paths: list[Path]) -> list[Path]:
    """收集测试文件：目录递归展开，文件直取（跳过 __pycache__）。"""
    files: list[Path] = []
    seen: set[Path] = set()
    for p in scan_paths:
        for fp in sorted(_candidates(p)):
            if "__pycache__" in fp.parts or fp in seen:
                continue
            seen.add(fp)
            files.append(fp)
    return files


def extract_test_reqs(test_files: list[Path]) -> dict[str, list[str]]:
    """提取测试文件中的 @test REQ-* 注解 -> {test_name: [reqs]}。"""
    mapping: dict[str, list[str]] = {}
    for fp in test_files:
        content = fp.read_text(encoding="utf-8")
        # 匹配 @test REQ-* 注解和其后的 def test_xxx
        pattern = re.compile(r"# @test (REQ-[\w-]+)[\s\S]*?def (test_\w+)")
        for m in pattern.finditer(content):
            req, test_name = m.group(1), m.group(2)
            mapping.setdefault(test_name, []).append(req)
    return mapping


def _score(reqs: list[str], missing: list[str]) -> tuple[float, str]:
    """覆盖率得分与对齐状态。"""
    score = round((len(reqs) - len(missing)) / len(reqs) * 100, 1) if reqs else 0.0
    status = "PASS" if score >= 80 and not missing else "FAIL"
    return score, status


def _scan_path_strings(scan_paths: list[Path], root: Path) -> list[str]:
    return [str(p.relative_to(root)) if p.is_relative_to(root) else str(p) for p in scan_paths]


def _misaligned(missing: list[str]) -> list[dict[str, str]]:
    return [
        {"test_name": req, "spec_requirement": req, "gap": "Missing @test annotation"}
        for req in missing
    ]


def build_report(
    spec_path: Path = SPEC,
    root: Path = ROOT,
    out_path: Path = OUT,
) -> dict:
    """生成对齐报告并落盘，返回报告 dict（便于测试断言）。"""
    spec_content = spec_path.read_text(encoding="utf-8")
    reqs = extract_reqs(spec_content)
    scan_paths, scan_source = resolve_scan_paths(spec_content, root)
    test_files = collect_test_files(scan_paths)
    test_reqs = extract_test_reqs(test_files)

    covered_reqs = {req for reqs_list in test_reqs.values() for req in reqs_list}
    missing = [req for req in reqs if req not in covered_reqs]
    score, alignment_status = _score(reqs, missing)

    report = {
        "alignment_status": alignment_status,
        "phase": 2,
        "score": score,
        "head_commit": get_head_commit(root),
        "spec_hash": get_spec_hash(spec_path),
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scan_scope": scan_source,
        "scan_paths": _scan_path_strings(scan_paths, root),
        "scanned_test_files": len(test_files),
        "misaligned_tests": _misaligned(missing),
        "anti_pattern_detected": False,
        "errors": [],
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成 test-alignment-report.json（#367 EVIDENCE-GATE）"
    )
    parser.add_argument("--spec", type=Path, default=SPEC, help="specification.yaml 路径")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（扫描目录与 git 归属锚点）")
    parser.add_argument("--output", type=Path, default=OUT, help="报告输出路径")
    args = parser.parse_args(argv)

    report = build_report(args.spec, args.root, args.output)
    missing = [m["spec_requirement"] for m in report["misaligned_tests"]]
    print(
        f"alignment_status={report['alignment_status']} score={report['score']}"
        f" reqs={len(extract_reqs(args.spec.read_text(encoding='utf-8')))}"
        f" scan[{report['scan_scope']}]={report['scan_paths']} missing={missing}"
    )
    return 0 if report["alignment_status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
