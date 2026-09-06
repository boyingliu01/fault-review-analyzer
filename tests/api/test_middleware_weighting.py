"""S7: RateLimiter 加权计数测试（design §4.6, REQ-6 AC-6.1）。

内部记账 = 权重 × 5 整数（GET 每次 +1，POST/UPLOAD 每次 +5），
阈值 = requests_per_minute × 5（60 配额 → 300 记账 ≈ 60 POST/min）；
remaining 返回值按 ÷5 取整（等效 POST 剩余数）；
X-RateLimit-Limit 头固定返回等效 POST 配额（m10）。
向后兼容：单参数 is_allowed 默认 POST 权重，POST 配额语义不变。
"""

import time

from fastapi.testclient import TestClient

from src.api.middleware import RateLimiter
from src.api.server import create_app


class TestRateLimiterWeighting:
    """加权记账单元测试（design §4.6）。"""

    def test_get_requests_weight_one(self, monkeypatch):
        """GET 每次 +1：60 配额（阈值 300）下 300 个 GET 允许、第 301 个拒绝。"""
        now = 0.0
        monkeypatch.setattr(time, "time", lambda: now)
        limiter = RateLimiter(requests_per_minute=60)
        for _ in range(300):
            allowed, _remaining = limiter.is_allowed("client", weight=1)
            assert allowed is True

        allowed, remaining = limiter.is_allowed("client", weight=1)
        assert allowed is False
        assert remaining == 0

    def test_post_requests_weight_five(self):
        """POST 每次 +5：60 配额下 60 个 POST 允许、第 61 个拒绝（POST 配额不变）。"""
        limiter = RateLimiter(requests_per_minute=60)
        for index in range(60):
            allowed, remaining = limiter.is_allowed("client", weight=5)
            assert allowed is True
            assert remaining == 59 - index

        allowed, remaining = limiter.is_allowed("client", weight=5)
        assert allowed is False
        assert remaining == 0

    def test_get_does_not_displace_post_quota(self, monkeypatch):
        """AC-6.1: GET 不挤占 POST 配额——30 个 GET 仅占 6 个 POST 等效额度。"""
        limiter = RateLimiter(requests_per_minute=60)
        for _ in range(30):
            limiter.is_allowed("client", weight=1)

        # 30 个 GET 记账 30，等效 POST 剩余 (300-30)//5 = 54，扣掉本次 POST 后 53
        allowed, remaining = limiter.is_allowed("client", weight=5)
        assert allowed is True
        assert remaining == 53

        # 继续放行剩余 53 个 POST，之后才超限
        for _ in range(53):
            allowed, _remaining = limiter.is_allowed("client", weight=5)
            assert allowed is True
        allowed, remaining = limiter.is_allowed("client", weight=5)
        assert allowed is False
        assert remaining == 0

    def test_remaining_is_post_equivalent(self):
        """remaining ÷5 取整返回等效 POST 数：3 个 GET 后 (300-3)//5 = 59。"""
        limiter = RateLimiter(requests_per_minute=60)
        for _ in range(3):
            allowed, remaining = limiter.is_allowed("client", weight=1)
        assert remaining == 59

    def test_default_weight_is_post(self):
        """向后兼容：单参数调用默认 POST 权重（现有测试同款调用模式）。"""
        limiter = RateLimiter(requests_per_minute=2)
        allowed, remaining = limiter.is_allowed("client")
        assert allowed is True
        assert remaining == 1  # (10-5)//5

    def test_window_expiry_frees_budget(self, monkeypatch):
        """窗口过期后记账清零（与未加权窗口语义一致）。"""
        now = 0.0
        monkeypatch.setattr(time, "time", lambda: now)
        limiter = RateLimiter(requests_per_minute=2)
        limiter.is_allowed("client")

        now = 61.0
        allowed, remaining = limiter.is_allowed("client")
        assert allowed is True
        assert remaining == 1  # (10-5)//5，新窗口


class TestMiddlewareWeightingIntegration:
    """中间件集成：响应头与 429 行为（AC-6.1 头语义）。"""

    def test_limit_header_is_post_quota(self):
        """X-RateLimit-Limit 固定返回等效 POST 配额（m10），不随 GET 加权放大。"""
        app = create_app(valid_tokens={"t"}, rate_limit_requests=10)

        with TestClient(app) as client:
            response = client.get("/clusters", headers={"X-API-Token": "t"})
            assert response.status_code == 200
            assert int(response.headers["X-RateLimit-Limit"]) == 10
            # GET 记账 1：(50-1)//5 = 9，remaining 头返回等效 POST 剩余
            assert int(response.headers["X-RateLimit-Remaining"]) == 9

    def test_gets_do_not_exhaust_post_quota(self):
        """AC-6.1 集成: rpm=2 下 2 GET + 2 POST 均放行、第 3 个 POST 429。"""
        app = create_app(allow_unauthenticated=True, rate_limit_requests=2)

        with TestClient(app) as client:
            for _ in range(2):
                assert client.get("/clusters").status_code != 429
            for _ in range(2):
                assert client.post("/analyze", json={}).status_code != 429
            assert client.post("/analyze", json={}).status_code == 429

    def test_post_quota_unchanged(self):
        """POST 配额语义不变（向后兼容）：rpm=1 下 1 个 POST 放行、第 2 个 429。"""
        app = create_app(allow_unauthenticated=True, rate_limit_requests=1)

        with TestClient(app) as client:
            response = client.post("/analyze", json={})
            assert response.status_code != 429
            response = client.post("/analyze", json={})
            assert response.status_code == 429

    def test_gets_get_widened_quota(self):
        """GET 配额放宽：rpm=1（阈值 5）下 5 个 GET 放行、第 6 个 429。"""
        app = create_app(allow_unauthenticated=True, rate_limit_requests=1)

        with TestClient(app) as client:
            for _ in range(5):
                assert client.get("/clusters").status_code != 429
            assert client.get("/clusters").status_code == 429
