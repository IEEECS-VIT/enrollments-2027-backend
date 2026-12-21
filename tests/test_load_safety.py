"""Behaviour that keeps a worker fast and small under load."""

from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from firebase_admin import auth, exceptions

from app.auth import firebase as fb
from app.config import Settings
from app.db.db import Database
from app.dependencies import get_domains_repository


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


class RevocationCacheTests(unittest.TestCase):
    def setUp(self):
        fb.clear_account_state_cache()
        self.addCleanup(fb.clear_account_state_cache)
        patches = [
            patch.object(fb, "init_firebase"),
            patch.object(fb.auth, "verify_id_token", return_value={"uid": "u1", "iat": 1_000}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.verify = fb.auth.verify_id_token

    def use(self, **overrides):
        p = patch.object(fb, "get_settings", return_value=_settings(**overrides))
        p.start()
        self.addCleanup(p.stop)

    def user(self, disabled=False, valid_after_ms=0):
        return SimpleNamespace(disabled=disabled, tokens_valid_after_timestamp=valid_after_ms)

    def test_signature_checked_locally_and_account_state_cached(self):
        self.use(auth_revocation_cache_seconds=300)
        with patch.object(fb.auth, "get_user", return_value=self.user()) as get_user:
            self.assertEqual(fb.verify_id_token("t")["uid"], "u1")
            self.assertEqual(fb.verify_id_token("t")["uid"], "u1")
        self.verify.assert_called_with("t", check_revoked=False)
        self.assertEqual(self.verify.call_count, 2)
        get_user.assert_called_once_with("u1")

    def test_cache_expires(self):
        self.use(auth_revocation_cache_seconds=300)
        with patch.object(fb.auth, "get_user", return_value=self.user()) as get_user, \
                patch.object(fb, "monotonic", return_value=10.0) as clock:
            fb.verify_id_token("t")
            clock.return_value = 309.0
            fb.verify_id_token("t")
            self.assertEqual(get_user.call_count, 1)
            clock.return_value = 310.0
            fb.verify_id_token("t")
            self.assertEqual(get_user.call_count, 2)

    def test_zero_ttl_checks_every_request(self):
        self.use(auth_revocation_cache_seconds=0)
        with patch.object(fb.auth, "get_user", return_value=self.user()) as get_user:
            fb.verify_id_token("t")
            fb.verify_id_token("t")
        self.assertEqual(get_user.call_count, 2)

    def test_revoked_token_rejected(self):
        self.use()
        # Token issued at 1000 s; sessions revoked at 1000.5 s.
        with patch.object(fb.auth, "get_user", return_value=self.user(valid_after_ms=1_000_500)):
            with self.assertRaises(fb.TokenVerificationError):
                fb.verify_id_token("t")

    def test_token_issued_after_revocation_accepted(self):
        self.use()
        with patch.object(fb.auth, "get_user", return_value=self.user(valid_after_ms=1_000_000)):
            self.assertEqual(fb.verify_id_token("t")["uid"], "u1")

    def test_disabled_account_rejected(self):
        self.use()
        with patch.object(fb.auth, "get_user", return_value=self.user(disabled=True)):
            with self.assertRaises(fb.TokenVerificationError):
                fb.verify_id_token("t")

    def test_deleted_account_rejected(self):
        self.use()
        missing = auth.UserNotFoundError("gone")
        with patch.object(fb.auth, "get_user", side_effect=missing):
            with self.assertRaises(fb.TokenVerificationError):
                fb.verify_id_token("t")

    def test_firebase_outage_is_unavailable_not_invalid(self):
        self.use()
        outage = exceptions.UnavailableError("down")
        with patch.object(fb.auth, "get_user", side_effect=outage):
            with self.assertRaises(fb.TokenVerificationUnavailable):
                fb.verify_id_token("t")

    def test_failed_lookup_is_not_cached(self):
        self.use(auth_revocation_cache_seconds=300)
        outage = exceptions.UnavailableError("down")
        with patch.object(fb.auth, "get_user", side_effect=[outage, self.user()]) as get_user:
            with self.assertRaises(fb.TokenVerificationUnavailable):
                fb.verify_id_token("t")
            self.assertEqual(fb.verify_id_token("t")["uid"], "u1")
        self.assertEqual(get_user.call_count, 2)


class SharedSessionTests(unittest.TestCase):
    def test_one_session_per_process_one_resource_per_thread(self):
        with patch("app.db.db.boto3.Session") as session_cls:
            session = session_cls.return_value
            session.resource.side_effect = lambda *a, **k: object()
            db = Database()
            seen = []
            threads = [threading.Thread(target=lambda: seen.append(db.resource)) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            again = db.resource
        session_cls.assert_called_once_with()
        self.assertEqual(session.resource.call_count, 9)
        self.assertEqual(len({id(r) for r in seen}), 8)
        self.assertIs(again, db.resource)


class CatalogTtlTests(unittest.TestCase):
    def test_catalog_ttl_comes_from_settings(self):
        get_domains_repository.cache_clear()
        self.addCleanup(get_domains_repository.cache_clear)
        with patch("app.dependencies.get_settings", return_value=_settings(catalog_cache_seconds=900)), \
                patch("app.db.db.boto3.Session"):
            repo = get_domains_repository(Database())
        self.assertEqual(repo.CATALOG_TTL_SECONDS, 900)

    def test_defaults(self):
        settings = _settings()
        self.assertEqual(settings.threadpool_size, 20)
        self.assertEqual(settings.catalog_cache_seconds, 600)
        self.assertEqual(settings.auth_revocation_cache_seconds, 300)


if __name__ == "__main__":
    unittest.main()
