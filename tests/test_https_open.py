"""`scripts._common.open_https` 的协议拒绝测试。"""

import pytest

from scripts._common import (
    ProtocolError,
    _absolute_redirect_url,
    _https_origin,
    _HttpsOnlyRedirectHandler,
    _keep_auth_unredirected,
    open_https,
)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://example.com/",
        "ftp://example.com/",
        "https://",
    ],
)
def test_open_https_rejects_non_https(url):
    with pytest.raises(ProtocolError):
        open_https(url)


@pytest.mark.parametrize("url", ["https://:443/", "https://user@/"])
def test_open_https_rejects_missing_hostname(url):
    with pytest.raises(ProtocolError):
        open_https(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:bad/",
        "https://" + "user" + ":" + "pass" + "@example.com/",
    ],
)
def test_open_https_rejects_bad_port_or_userinfo(url):
    with pytest.raises(ProtocolError):
        open_https(url)


def test_open_https_rejects_host_outside_allowlist():
    with pytest.raises(ProtocolError, match="允许列表"):
        open_https("https://evil.example.com/", allowed_host="docs.example.com")
    with pytest.raises(ProtocolError, match="端口"):
        open_https("https://docs.example.com:8443/", allowed_host="docs.example.com")


def test_redirect_handler_rejects_non_https():
    handler = _HttpsOnlyRedirectHandler()
    with pytest.raises(ProtocolError):
        handler.redirect_request(None, None, 302, "Found", {}, "http://example.com/")


def test_redirect_handler_rejects_cross_host_https():
    class _Request:
        full_url = "https://docs.example.com/a.md"

    handler = _HttpsOnlyRedirectHandler()
    with pytest.raises(ProtocolError, match="跨源"):
        handler.redirect_request(
            _Request(), None, 302, "Found", {}, "https://other.example.com/a.md"
        )


def test_redirect_origin_normalizes_default_port():
    assert _https_origin("https://docs.example.com/a") == _https_origin(
        "https://docs.example.com:443/a"
    )
    assert _https_origin("https://docs.example.com/a") != _https_origin(
        "https://docs.example.com:8443/a"
    )
    assert _https_origin("https://docs.example.com./a") == _https_origin(
        "https://docs.example.com/a"
    )


def test_absolute_redirect_url_resolves_relative_location():
    class _Request:
        full_url = "https://docs.example.com/a.md"

    assert _absolute_redirect_url(_Request(), "/next.md") == "https://docs.example.com/next.md"


def test_keep_auth_unredirected():
    class _Req:
        def get_header(self, name: str) -> str:
            return "Bearer token" if name == "Authorization" else ""

    class _Redirected:
        def __init__(self) -> None:
            self.removed: list[str] = []
            self.unredirected: dict[str, str] = {}
            self.headers = {"Authorization": "Bearer token"}

        def remove_header(self, name: str) -> None:
            self.removed.append(name)
            self.headers.pop(name, None)

        def add_unredirected_header(self, name: str, value: str) -> None:
            self.unredirected[name] = value

    redirected = _Redirected()
    assert _keep_auth_unredirected(_Req(), redirected) is redirected
    assert redirected.removed == ["Authorization"]
    assert redirected.unredirected == {"Authorization": "Bearer token"}
