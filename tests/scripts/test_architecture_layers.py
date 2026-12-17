"""Gate 6 必须实际分类 Python 文件，并阻断新增的跨层依赖。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _gate() -> Path:
    executable = shutil.which("xp-gate")
    if not executable:
        pytest.skip("需要安装支持 Python 层检查的 xp-gate")
    package = Path(executable).resolve().parents[1]
    script = package / "gate-6-layers.sh"
    if not script.is_file():
        pytest.skip("无法定位 xp-gate 的层检查脚本")
    return script


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_gate())],
        cwd=root,
        env={k: v for k, v in os.environ.items() if not k.startswith("XP_GATE_LAYER_")},
        text=True,
        capture_output=True,
        check=False,
    )


def test_project_layers_are_actually_classified() -> None:
    result = _run(ROOT)
    assert result.returncode in (0, 3), result.stdout + result.stderr
    # 检查器只有两个合法判据：干净态 `layers_checked`（rc=0）与存量态
    # `layers_checked_baselined`（rc=3），后者包含前者。旧断言里的
    # `layers_checked_clean` 在检查器里根本不存在（死字符串）——层策略裁定
    # 清零（2026-12-17）之前一直走存量态，它才没暴露。
    assert "layers_checked" in result.stdout, result.stdout + result.stderr
    assert "nothing was actually checked" not in result.stdout
    assert "layer_config_matches_no_files" not in result.stdout


def test_baseline_has_unique_measured_edges() -> None:
    baseline = json.loads((ROOT / ".layer-baseline.json").read_text())
    accepted = baseline["accepted"]
    keys = {(x["file"], x["from"], x["to"], x["imports"]) for x in accepted}
    assert len(keys) == len(accepted)
    assert not any(x["to"] == "unclassified-src" for x in accepted)


def test_new_unlisted_python_import_blocks(tmp_path: Path) -> None:
    for layer in ("domain", "api"):
        folder = tmp_path / "src" / layer
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text("")
    (tmp_path / "src/domain/service.py").write_text("from src.api import client\n")
    (tmp_path / "src/api/client.py").write_text("value = 1\n")
    (tmp_path / "architecture.yaml").write_text(
        'layers:\n  - name: domain\n    pattern: "src/domain/**"\n'
        '    allowedImports: []\n  - name: api\n    pattern: "src/api/**"\n'
        "    allowedImports: []\n"
    )
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    result = _run(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "layer_violation_unlisted_import" in result.stdout
