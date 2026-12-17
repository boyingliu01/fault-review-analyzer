"""sanitize_output.py 脱敏导出脚本单元测试（rank6/f6h）。

- 故障单号一致性映射: 同号同映射、不同号递增、id_base 可调、
  长数字/小数/已有占位号不误伤
- 内网域占位: 经 inner_domains 注入(脚本不内置真实域名),
  完整域与裸子域形态均命中
- 邮箱打码: 非白名单 -> <redacted>@example.com, example.com/org 精确域保留
- 私网 IP: 10/172.16-31/192.168 命中, 回环与公网保留
- 客户名/关键词: 子串匹配(紧贴中文也命中)、大小写不敏感、长词优先
- sanitize_tree: 结构保持、原文件不动、二进制跳过
- main: 源目录不存在 exit 1、成功 exit 0、SANITIZE_* 环境变量生效

fixture 均为虚构样本(单号 11223344/11999999 非真实分析用号,
域名 dev.corp-internal.example 非真实域)。
"""

from pathlib import Path
from typing import Any

import pytest

from scripts.sanitize_output import Sanitizer, main, sanitize_tree

_TEST_DOMAIN = "dev.corp-internal.example"


class TestSanitizer:
    """故障单号一致性映射：同号同映射、不同号递增、id_base 可调、不误伤。"""

    def test_fault_id_consistent_mapping(self) -> None:
        s = Sanitizer()
        out, rep = s.sanitize_text("单11223344 复发于11223344，另见11999999")
        assert "11223344" not in out and "11999999" not in out
        placeholder = s.id_map["11223344"]
        assert out.count(str(placeholder)) == 2
        assert s.id_map["11999999"] == placeholder + 1
        assert rep.replacements["fault_id"] == 3

    def test_fault_id_respects_id_base(self) -> None:
        s = Sanitizer(id_base=90010001)
        out, _ = s.sanitize_text("11223344 与 11223344")
        assert out == "90010001 与 90010001"

    def test_fault_id_no_false_positive_on_other_numbers(self) -> None:
        s = Sanitizer()
        text = "123456789011 11.5 90000016 耗时11223344ms"
        out, rep = s.sanitize_text(text)
        # 11 位长数字内部有数字锚不命中; 小数不命中; 9 开头占位号保留
        assert "123456789011" in out and "11.5" in out and "90000016" in out
        # "11223344ms" 数字后接字母(非数字锚) -> 命中(宁可多脱)
        assert "11223344ms" not in out
        assert rep.replacements["fault_id"] == 1

    def test_fault_id_inside_url_path(self) -> None:
        s = Sanitizer()
        out, _ = s.sanitize_text("https://x.example.com/task/11223344/detail")
        assert "11223344" not in out
        assert "/task/90010001/detail" in out


class TestSanitizerEndpointsAndEmails:
    """内网域占位与邮箱打码：注入才生效、白名单只认精确域。"""

    def test_inner_domain_placeholder(self) -> None:
        s = Sanitizer(inner_domains=[_TEST_DOMAIN])
        out, rep = s.sanitize_text(f"https://{_TEST_DOMAIN}/portal/x")
        assert _TEST_DOMAIN not in out
        assert out == "https://your-rdev-platform.example.com/portal/x"
        assert rep.replacements["endpoint"] == 1

    def test_inner_domain_bare_form(self) -> None:
        # 去 TLD 的裸形态(如 "grep dev.corp-internal = 0")同属内网身份, 须命中
        s = Sanitizer(inner_domains=[_TEST_DOMAIN])
        bare = _TEST_DOMAIN.rsplit(".", 1)[0]
        out, rep = s.sanitize_text(f"git grep {bare} = 0 处")
        assert bare not in out
        assert "git grep your-rdev-platform.example.com = 0 处" in out
        assert rep.replacements["endpoint"] == 1

    def test_inner_domain_not_configured_is_noop(self) -> None:
        # 未注入内网域列表时端点规则不启用(脚本不内置真实域名)
        out, rep = Sanitizer().sanitize_text(f"https://{_TEST_DOMAIN}/x")
        assert _TEST_DOMAIN in out
        assert "endpoint" not in rep.replacements

    def test_email_masked_and_example_whitelist(self) -> None:
        s = Sanitizer()
        out, rep = s.sanitize_text("a@foo.com 与 x@example.com 与 y@example.org")
        assert "<redacted>@example.com" in out
        assert "x@example.com" in out and "y@example.org" in out
        assert rep.replacements["email"] == 1

    def test_email_subdomain_not_whitelisted(self) -> None:
        # 精确域白名单: 子域伪 example 域也打码
        s = Sanitizer()
        out, _ = s.sanitize_text("user@sub.example.com")
        assert out == "<redacted>@example.com"

    def test_email_bearing_inner_domain_fully_masked(self) -> None:
        # 域规则先替换域名, 邮箱规则随后把残余整体打码
        s = Sanitizer(inner_domains=[_TEST_DOMAIN])
        out, _ = s.sanitize_text(f"b@{_TEST_DOMAIN}")
        assert out == "<redacted>@example.com"


class TestSanitizerIpAndNames:
    """私网 IP、客户名与关键词：锚定/邻接/长词优先的行为锁定。"""

    def test_private_ip(self) -> None:
        out, rep = Sanitizer().sanitize_text(
            "10.1.2.3 172.16.0.9 172.31.255.1 192.168.1.1 127.0.0.1 8.8.8.8 172.32.0.1"
        )
        assert out.count("<private-ip>") == 4
        assert "127.0.0.1" in out and "8.8.8.8" in out and "172.32.0.1" in out
        assert rep.replacements["private_ip"] == 4

    def test_private_ip_chinese_adjacent_and_longer_octets(self) -> None:
        s = Sanitizer()
        out, _ = s.sanitize_text("地址10.1.2.3 与 110.1.2.3 与 10.1.2.31")
        # 中文邻接须命中; "110.1.2.3"内部截取被数字锚阻止; 完整第4段31一起替换
        assert out == "地址<private-ip> 与 110.1.2.3 与 <private-ip>"

    def test_private_ip_dot_adjacency(self) -> None:
        s = Sanitizer()
        out, rep = s.sanitize_text("10.0.0.1.png 和 .10.0.0.1 与 1.10.1.2.3")
        # 尾部点邻接("10.0.0.1.png")与头部点邻接(".10.0.0.1")的 IP 主体均命中
        # (前导点属标点保留, IP 主体脱掉; 旧 (?<![\d.]) 会整体漏脱)
        assert out == "<private-ip>.png 和 .<private-ip> 与 1.10.1.2.3"
        # 5 段版本号 "1.10.1.2.3" 因 ".10" 前导形态被排除, 不误伤
        assert rep.replacements["private_ip"] == 2

    def test_customer_names_case_insensitive_and_chinese_adjacent(self) -> None:
        s = Sanitizer(customer_names=["FooBar"])
        out, rep = s.sanitize_text("对接FooBar系统 与 fooBar 服务, FOOBAR 处理")
        assert "FooBar" not in out and "fooBar" not in out and "FOOBAR" not in out
        assert out.count("Customer") == 3
        assert rep.replacements["customer"] == 3

    def test_customer_names_long_word_first(self) -> None:
        # 长词优先: "FooBar"须整体匹配, 避免先替换 Foo 留下 "Bar" 残片
        s = Sanitizer(customer_names=["Foo", "FooBar"])
        out, _ = s.sanitize_text("FooBar 与 Foo")
        assert out == "Customer 与 Customer"

    def test_keywords_replaced(self) -> None:
        s = Sanitizer(keywords=["proj-x", "secret-token"])
        out, rep = s.sanitize_text("proj-x 携带 secret-token-123")
        assert "proj-x" not in out and "secret-token" not in out
        assert rep.replacements["keyword"] == 2

    def test_no_rules_configured_is_noop_for_those_rules(self) -> None:
        out, rep = Sanitizer().sanitize_text("FooBar proj-x")
        assert out == "FooBar proj-x"
        assert "customer" not in rep.replacements and "keyword" not in rep.replacements


class TestSanitizeTree:
    """目录级导出行为。"""

    def test_tree_end_to_end(self, tmp_path: Path) -> None:
        src = tmp_path / "output"
        (src / "sub").mkdir(parents=True)
        (src / "report.md").write_text(f"单 11223344 见 https://{_TEST_DOMAIN}/x", "utf-8")
        (src / "sub" / "data.json").write_text('{"urId": 11223344}', "utf-8")
        (src / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (src / "gbk.txt").write_bytes("中文".encode("gbk"))
        out_dir = tmp_path / "sanitized"

        s = Sanitizer(inner_domains=[_TEST_DOMAIN])
        done, skipped, total = sanitize_tree(src, out_dir, s)

        assert done == 2 and skipped == 2
        exported = (out_dir / "report.md").read_text("utf-8")
        assert "11223344" not in exported and _TEST_DOMAIN not in exported
        assert "90010001" in exported and "your-rdev-platform.example.com" in exported
        assert '"urId": 90010001' in (out_dir / "sub" / "data.json").read_text("utf-8")
        # 原文件不动
        assert "11223344" in (src / "report.md").read_text("utf-8")
        # 跳过文件不导出
        assert not (out_dir / "img.png").exists()
        assert not (out_dir / "gbk.txt").exists()
        assert total["fault_id"] == 2

    def test_empty_source_dir(self, tmp_path: Path) -> None:
        src = tmp_path / "output"
        src.mkdir()
        done, skipped, total = sanitize_tree(src, tmp_path / "out", Sanitizer())
        assert done == 0 and skipped == 0 and sum(total.values()) == 0


class TestMain:
    """CLI 退出码与环境变量。"""

    def test_missing_source_exits_1(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--src", str(tmp_path / "nope")]) == 1
        assert "源目录不存在" in capsys.readouterr().out

    def test_success_exits_0(self, tmp_path: Path) -> None:
        src = tmp_path / "o"
        src.mkdir()
        (src / "a.md").write_text("x", "utf-8")
        out_dir = tmp_path / "s"
        assert main(["--src", str(src), "--out-dir", str(out_dir)]) == 0
        assert (out_dir / "a.md").read_text("utf-8") == "x"

    def test_env_customer_names(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        src = tmp_path / "o"
        src.mkdir()
        (src / "a.md").write_text("对接FooBar系统", "utf-8")
        monkeypatch.setenv("SANITIZE_CUSTOMER_NAMES", "FooBar")
        out_dir = tmp_path / "s"
        assert main(["--src", str(src), "--out-dir", str(out_dir)]) == 0
        assert (out_dir / "a.md").read_text("utf-8") == "对接Customer系统"

    def test_env_inner_domains(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        src = tmp_path / "o"
        src.mkdir()
        (src / "a.md").write_text(f"见 https://{_TEST_DOMAIN}/x", "utf-8")
        monkeypatch.setenv("SANITIZE_INNER_DOMAINS", _TEST_DOMAIN)
        out_dir = tmp_path / "s"
        assert main(["--src", str(src), "--out-dir", str(out_dir)]) == 0
        exported = (out_dir / "a.md").read_text("utf-8")
        assert _TEST_DOMAIN not in exported
        assert "your-rdev-platform.example.com" in exported

    def test_id_mapping_printed_to_stdout_only(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        src = tmp_path / "o"
        src.mkdir()
        (src / "a.md").write_text("单11223344", "utf-8")
        out_dir = tmp_path / "s"
        assert main(["--src", str(src), "--out-dir", str(out_dir)]) == 0
        captured = capsys.readouterr().out
        assert "11223344 -> 90010001" in captured
        # 映射表不落盘: 导出物不含映射对照
        exported = (out_dir / "a.md").read_text("utf-8")
        assert "11223344" not in exported


@pytest.mark.parametrize(
    ("kwargs", "text", "expected"),
    [
        ({"customer_names": ["Bar"]}, "Bar", "Customer"),
        ({"keywords": ["k"]}, "k", "***"),
        (
            {"inner_domains": ["a.b.example"]},
            "x.a.b.example/y",
            "x.your-rdev-platform.example.com/y",
        ),
    ],
)
def test_smoke_rules(kwargs: dict[str, Any], text: str, expected: str) -> None:
    out, _ = Sanitizer(**kwargs).sanitize_text(text)
    assert out == expected
