"""Rate limits (per IP in middleware, per account after sign-in) and the /config cache."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

import app.api.config as config_api
import app.auth.firebase as fb
from app.auth.dependencies import get_token_claims
from app.config import Settings, get_settings
from app.dependencies import get_app_flags_cache, get_database, get_domains_repository
from app.main import create_app
from app.rate_limit import SlidingWindowLimiter, client_key
from test_repositories import MemoryDatabase

SECRET = "relay-secret-for-tests"


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class SlidingWindowLimiterTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.limiter = SlidingWindowLimiter(clock=self.clock)

    def test_allows_up_to_the_limit_then_rejects_with_retry_after(self):
        for _ in range(3):
            self.assertIsNone(self.limiter.hit("a", 3))
        retry = self.limiter.hit("a", 3)
        self.assertIsInstance(retry, int)
        self.assertGreaterEqual(retry, 1)
        # Other keys are independent.
        self.assertIsNone(self.limiter.hit("b", 3))

    def test_rejected_requests_are_not_counted_and_capacity_returns(self):
        for _ in range(3):
            self.limiter.hit("a", 3)
        for _ in range(10):
            self.assertIsNotNone(self.limiter.hit("a", 3))
        retry = self.limiter.hit("a", 3)
        self.clock.now += retry
        self.assertIsNone(self.limiter.hit("a", 3))

    def test_retry_after_is_never_too_early(self):
        for limit in (1, 2, 5, 120):
            limiter = SlidingWindowLimiter(clock=self.clock)
            for _ in range(limit):
                limiter.hit("k", limit)
            retry = limiter.hit("k", limit)
            # One second before the advertised time it must still refuse.
            self.clock.now += retry - 1
            self.assertIsNotNone(limiter.hit("k", limit), limit)
            self.clock.now += 1
            self.assertIsNone(limiter.hit("k", limit), limit)

    def test_previous_window_still_counts_partly(self):
        for _ in range(4):
            self.limiter.hit("a", 4)
        self.clock.now += 60  # next window starts; previous weighs ~100%
        self.assertIsNotNone(self.limiter.hit("a", 4))
        self.clock.now += 59  # previous weighs ~2%
        self.assertIsNone(self.limiter.hit("a", 4))

    def test_memory_is_bounded(self):
        limiter = SlidingWindowLimiter(max_keys=50, clock=self.clock)
        for i in range(500):
            limiter.hit(f"k{i}", 10)
        self.assertLessEqual(len(limiter), 50)

    def test_idle_keys_are_pruned(self):
        for i in range(20):
            self.limiter.hit(f"k{i}", 10)
        self.clock.now += 121
        self.limiter.hit("fresh", 10)
        self.assertEqual(len(self.limiter), 1)


class ClientKeyTests(unittest.TestCase):
    def scope(self, headers=(), client=("203.0.113.9", 5000)):
        return {"headers": [(k.encode(), v.encode()) for k, v in headers], "client": client}

    def test_relay_with_matching_secret_uses_client_ip_header(self):
        scope = self.scope([("x-relay-secret", SECRET), ("x-client-ip", "198.51.100.7")])
        self.assertEqual(client_key(scope, SECRET), ("198.51.100.7", True))

    def test_ipv6_client_ip_is_normalised(self):
        scope = self.scope([("x-relay-secret", SECRET), ("x-client-ip", "2001:DB8::1")])
        self.assertEqual(client_key(scope, SECRET), ("2001:db8::1", True))

    def test_wrong_or_missing_secret_falls_back_to_connecting_ip(self):
        for headers in (
            [("x-relay-secret", "wrong"), ("x-client-ip", "198.51.100.7")],
            [("x-client-ip", "198.51.100.7")],
        ):
            self.assertEqual(client_key(self.scope(headers), SECRET), ("203.0.113.9", False))

    def test_header_is_ignored_when_no_secret_is_configured(self):
        scope = self.scope([("x-relay-secret", ""), ("x-client-ip", "198.51.100.7")])
        self.assertEqual(client_key(scope, None), ("203.0.113.9", False))
        self.assertEqual(client_key(scope, ""), ("203.0.113.9", False))

    def test_invalid_client_ip_is_treated_as_direct(self):
        for bad in ("not-an-ip", "1.2.3.4, 5.6.7.8", ""):
            scope = self.scope([("x-relay-secret", SECRET), ("x-client-ip", bad)])
            self.assertEqual(client_key(scope, SECRET), ("203.0.113.9", False), bad)

    def test_missing_client_info(self):
        self.assertEqual(client_key(self.scope(client=None), None), ("unknown", False))


class IpRateLimitMiddlewareTests(unittest.TestCase):
    def make_client(self, **overrides):
        settings = Settings(
            _env_file=None,
            cors_origins="https://students.example",
            rate_limit_direct_ip_per_minute=3,
            rate_limit_relay_ip_per_minute=5,
            relay_shared_secret=SECRET,
            **overrides,
        )
        get_app_flags_cache.cache_clear()
        get_domains_repository.cache_clear()
        self.addCleanup(get_app_flags_cache.cache_clear)
        self.addCleanup(get_domains_repository.cache_clear)
        with patch("app.main.get_settings", return_value=settings):
            app = create_app()
        db = MemoryDatabase()
        db.check_connection = lambda: None  # for /health
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_settings] = lambda: settings
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def test_direct_ip_is_limited_with_retry_after(self):
        client = self.make_client()
        for _ in range(3):
            self.assertEqual(client.get("/config").status_code, 200)
        response = client.get("/config")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json(), {"detail": "rate_limited"})
        self.assertGreaterEqual(int(response.headers["Retry-After"]), 1)

    def test_rejected_before_the_body_is_read(self):
        client = self.make_client()
        for _ in range(3):
            client.get("/config")
        response = client.post("/auth/register", content=b"{" * 10_000,
                                headers={"content-type": "application/json"})
        self.assertEqual(response.status_code, 429)

    def test_relay_traffic_is_keyed_by_student_ip_with_the_relay_limit(self):
        client = self.make_client()
        student_a = {"X-Relay-Secret": SECRET, "X-Client-IP": "198.51.100.1"}
        student_b = {"X-Relay-Secret": SECRET, "X-Client-IP": "198.51.100.2"}
        for _ in range(5):
            self.assertEqual(client.get("/config", headers=student_a).status_code, 200)
        self.assertEqual(client.get("/config", headers=student_a).status_code, 429)
        self.assertEqual(client.get("/config", headers=student_b).status_code, 200)
        # Direct traffic from the relay host's own IP has its own budget.
        self.assertEqual(client.get("/config").status_code, 200)

    def test_wrong_secret_counts_as_direct_traffic(self):
        client = self.make_client()
        forged = {"X-Relay-Secret": "guess", "X-Client-IP": "198.51.100.1"}
        for i in range(3):
            forged["X-Client-IP"] = f"198.51.100.{i + 1}"
            self.assertEqual(client.get("/config", headers=forged).status_code, 200)
        forged["X-Client-IP"] = "198.51.100.99"
        self.assertEqual(client.get("/config", headers=forged).status_code, 429)

    def test_health_and_preflight_are_exempt(self):
        client = self.make_client()
        for _ in range(3):
            client.get("/config")
        self.assertEqual(client.get("/config").status_code, 429)
        self.assertNotEqual(client.get("/health").status_code, 429)
        preflight = client.options("/config", headers={
            "Origin": "https://students.example",
            "Access-Control-Request-Method": "GET",
        })
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers["access-control-allow-origin"], "https://students.example")

    def test_429_carries_cors_headers_for_allowed_origins(self):
        client = self.make_client()
        headers = {"Origin": "https://students.example"}
        for _ in range(3):
            client.get("/config", headers=headers)
        response = client.get("/config", headers=headers)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["access-control-allow-origin"], "https://students.example")

    def test_disabled_flag_turns_limits_off(self):
        client = self.make_client(rate_limit_enabled=False)
        for _ in range(10):
            self.assertEqual(client.get("/config").status_code, 200)


class UserRateLimitTests(unittest.TestCase):
    def setUp(self):
        fb.clear_account_state_cache()
        self.addCleanup(fb.clear_account_state_cache)
        for target in (patch.object(fb, "init_firebase"),
                       patch.object(fb, "get_settings", return_value=Settings(_env_file=None))):
            target.start()
            self.addCleanup(target.stop)
        self.credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")
        self.limiter = SlidingWindowLimiter()
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(user_rate_limiter=self.limiter)))

    def call(self, uid, settings):
        decoded = {"uid": uid, "iat": 1_000, "email": f"{uid}@vitstudent.ac.in", "email_verified": True,
                   "firebase": {"sign_in_provider": "google.com"}}
        account = type("Account", (), {"disabled": False, "tokens_valid_after_timestamp": 0})()
        with patch.object(fb.auth, "verify_id_token", return_value=decoded), \
                patch.object(fb.auth, "get_user", return_value=account) as get_user:
            try:
                return get_token_claims(self.request, self.credentials, settings).uid, get_user.call_count
            except HTTPException as exc:
                return exc, get_user.call_count

    def test_each_account_has_its_own_budget(self):
        settings = Settings(_env_file=None, rate_limit_user_per_minute=2)
        self.assertEqual(self.call("alice", settings)[0], "alice")
        self.assertEqual(self.call("alice", settings)[0], "alice")
        exc, lookups = self.call("alice", settings)
        self.assertEqual(exc.status_code, 429)
        self.assertEqual(exc.detail, "rate_limited")
        self.assertGreaterEqual(int(exc.headers["Retry-After"]), 1)
        self.assertEqual(lookups, 0, "a limited request must not reach Firebase")
        self.assertEqual(self.call("bob", settings)[0], "bob")

    def test_disabled_flag_skips_the_account_limit(self):
        settings = Settings(_env_file=None, rate_limit_user_per_minute=1, rate_limit_enabled=False)
        for _ in range(5):
            self.assertEqual(self.call("alice", settings)[0], "alice")

    def test_account_limit_applies_over_http_regardless_of_ip(self):
        settings = Settings(_env_file=None, rate_limit_user_per_minute=2,
                            rate_limit_direct_ip_per_minute=1000, relay_shared_secret=SECRET)
        with patch("app.main.get_settings", return_value=settings):
            app = create_app()
        db = MemoryDatabase()
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_settings] = lambda: settings
        client = TestClient(app)
        self.addCleanup(client.close)
        decoded = {"uid": "alice", "iat": 1_000, "email": "alice@vitstudent.ac.in", "email_verified": True,
                   "firebase": {"sign_in_provider": "google.com"}}
        account = type("Account", (), {"disabled": False, "tokens_valid_after_timestamp": 0})()
        statuses = []
        with patch.object(fb.auth, "verify_id_token", return_value=decoded), \
                patch.object(fb.auth, "get_user", return_value=account):
            for i in range(3):
                headers = {"Authorization": "Bearer token", "X-Relay-Secret": SECRET,
                           "X-Client-IP": f"198.51.100.{i + 1}"}
                statuses.append(client.get("/auth/me", headers=headers).status_code)
        self.assertNotIn(429, statuses[:2])
        self.assertEqual(statuses[2], 429)


class ConfigCacheTests(unittest.TestCase):
    def make_client(self, **overrides):
        self.settings = Settings(_env_file=None, rate_limit_enabled=False, current_cycle=2027, **overrides)
        get_app_flags_cache.cache_clear()
        get_domains_repository.cache_clear()
        self.addCleanup(get_app_flags_cache.cache_clear)
        self.addCleanup(get_domains_repository.cache_clear)
        with patch("app.main.get_settings", return_value=self.settings):
            app = create_app()
        self.db = MemoryDatabase()
        app.dependency_overrides[get_database] = lambda: self.db
        app.dependency_overrides[get_settings] = lambda: self.settings
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def test_response_is_reused_until_it_expires(self):
        client = self.make_client(config_cache_seconds=5)
        with patch("app.api.config.monotonic", return_value=100.0) as clock, \
                patch.object(config_api, "_build_config", wraps=config_api._build_config) as build:
            self.assertEqual(client.get("/config").status_code, 200)
            client.get("/config")
            self.assertEqual(build.call_count, 1)
            clock.return_value = 104.9
            client.get("/config")
            self.assertEqual(build.call_count, 1)
            clock.return_value = 105.0
            client.get("/config")
            self.assertEqual(build.call_count, 2)

    def test_flag_change_rebuilds_immediately(self):
        client = self.make_client(config_cache_seconds=5)
        self.assertTrue(client.get("/config").json()["flags"]["enrollment_open"])
        self.settings.enrollment_open = False
        self.assertFalse(client.get("/config").json()["flags"]["enrollment_open"])

    def test_zero_disables_the_cache(self):
        client = self.make_client(config_cache_seconds=0)
        with patch.object(config_api, "_build_config", wraps=config_api._build_config) as build:
            client.get("/config")
            client.get("/config")
        self.assertEqual(build.call_count, 2)

    def test_errors_are_not_cached(self):
        client = self.make_client(config_cache_seconds=5)
        real = config_api._build_config
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise HTTPException(status_code=503, detail="database_unavailable")
            return real(*args, **kwargs)

        with patch.object(config_api, "_build_config", side_effect=flaky):
            self.assertEqual(client.get("/config").status_code, 503)
            self.assertEqual(client.get("/config").status_code, 200)
        self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
