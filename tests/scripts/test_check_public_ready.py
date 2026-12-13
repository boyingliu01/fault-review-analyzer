"""公开仓发布前扫描与脱敏工具的判据锁。

## 为什么这两个脚本必须有测试

它们是**最后一道防线**：一旦扫描器漏报，公司资产就随公开仓出去了；一旦脱敏器
误改，交付链的判据就变瞎。两者的失效都**静默**——扫描"通过"和扫描"什么都没看"
外观完全一样（这正是 `~/.dsh/AGENTS.md` 里"探针假阳性"那条纪律要防的形态）。

因此这里锁的不是"能跑"，而是三类可判假的性质：

1. **扫描器真的能抓到**：构造含敏感词/真实单号/内网 URL 的夹具，断言命中；
2. **扫描器不误报**：干净文本、合成单号（9xxxxx）必须零命中；
3. **白名单不放行整个文件**：白名单按 `(路径, 规则名)` 精确匹配，
   同一文件里**其它规则**仍须命中；且每条白名单必须有理由。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_SCRIPT = REPO_ROOT / "scripts" / "check_public_ready.py"
SANITIZE_SCRIPT = REPO_ROOT / "scripts" / "sanitize_public.py"


def _load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def scan() -> Any:
    return _load(SCAN_SCRIPT, "check_public_ready_ut")


@pytest.fixture(scope="module")
def sanitize() -> Any:
    return _load(SANITIZE_SCRIPT, "sanitize_public_ut")


class TestScannerCatches:
    """扫描器必须真的抓到三类泄露面——这是它存在的唯一理由。"""

    def test_company_term_is_caught(self, scan: Any) -> None:
        term = scan.COMPANY_TERMS[0]
        findings = scan._scan_one(
            "x.md", f"这里提到{term}平台", scan.re.compile("|".join(scan.COMPANY_TERMS), re.I)
        )
        assert any(f.rule == "公司标识" for f in findings), f"漏报公司标识：{term}"

    def test_internal_url_is_caught(self, scan: Any) -> None:
        text = "见 https://dev.iwhalecloud.com/portal/x"
        findings = scan._scan_one("x.md", text, re.compile("|".join(scan.COMPANY_TERMS), re.I))
        assert any(f.rule == "内网URL" for f in findings), "漏报内网 URL"

    def test_real_ticket_is_caught(self, scan: Any) -> None:
        findings = scan._scan_one("x.md", "故障单 11745664 已关闭", re.compile("z" * 3))
        assert any(f.rule == "真实单号" for f in findings), "漏报真实单号"

    def test_private_path_is_caught(self, scan: Any) -> None:
        findings = scan.scan_private_paths(["data/standards/production/java_coding_standards.json"])
        assert findings and findings[0].rule == "私有资产"


class TestScannerDoesNotOverreach:
    """不能把干净内容判成泄露——误报会让这道门禁被绕过。"""

    def test_clean_text_has_no_finding(self, scan: Any) -> None:
        assert scan._scan_one("x.md", "普通的实现说明，没有任何标识", re.compile("zzz")) == []

    def test_synthetic_ticket_is_not_real(self, scan: Any) -> None:
        """合成单号（9 开头）必须不命中——否则合成数据也会被判泄露。"""
        assert scan._scan_one("x.md", "示例单号 900001、900002", re.compile("zzz")) == []

    def test_example_domain_is_not_internal(self, scan: Any) -> None:
        text = "见 https://platform.example.com/portal/x"
        assert scan._scan_one("x.md", text, re.compile("zzz")) == []


class TestAllowlistDiscipline:
    """白名单不能被当"整文件豁免"用。"""

    def test_every_entry_has_reason(self, scan: Any) -> None:
        assert scan.check_allowlist_is_documented() == [], "白名单存在无理由条目——等于无声放行"

    def test_allowlist_is_per_rule_not_per_file(self, scan: Any) -> None:
        """同一文件里，白名单只放过它**声明的那一类**，其它规则仍须命中。

        这条防的是"某个文件进了白名单，于是它里面的真实单号也被放过"——
        即白名单退化成整文件豁免。
        """
        path = "scripts/check_public_ready.py"  # 只放行了 公司标识 / 内网URL
        assert (path, "公司标识") in scan._ALLOWLIST_REASONS
        # 同一路径下**未**声明的规则不受保护
        findings = scan._scan_one(path, "单号 11745664", re.compile("zzz"))
        assert any(f.rule == "真实单号" for f in findings), (
            "白名单按文件放行了其它规则——退化成整文件豁免"
        )


class TestSanitizer:
    """脱敏器只做"安全可判"的替换，且必须幂等。"""

    def test_brand_is_replaced(self, sanitize: Any) -> None:
        out, n = sanitize.sanitize_text("研发云平台")
        assert n == 1 and "研发云" not in out

    def test_internal_domain_is_replaced(self, sanitize: Any) -> None:
        out, _ = sanitize.sanitize_text("https://dev.iwhalecloud.com/x")
        assert "iwhalecloud" not in out

    def test_real_ticket_becomes_synthetic(self, sanitize: Any) -> None:
        out, _ = sanitize.sanitize_text("单号 11745664")
        assert "11745664" not in out
        assert "9000" in out, "真实单号应换成 9 开头的合成号"

    def test_idempotent(self, sanitize: Any) -> None:
        """重复执行不得二次改写——否则每次跑都产生新差异。"""
        once, _ = sanitize.sanitize_text("研发云 https://dev.iwhalecloud.com/x 单号 11745664")
        twice, n2 = sanitize.sanitize_text(once)
        assert twice == once and n2 == 0

    def test_delivery_chain_is_skipped(self, sanitize: Any) -> None:
        """交付链脚本的定义面不得被改——改了脱敏就失去判据。"""
        assert sanitize._should_skip("scripts/delivery_policy.py")
        assert sanitize._should_skip("scripts/check_public_ready.py")
        assert not sanitize._should_skip("src/api/client.py")
