from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.db import DatabaseError
from app.db.models import Domain, Round, RoundStatus, Subdomain
from app.db.repository import RoundsRepository
from app.dependencies import get_database, get_domains_repository
from app.main import create_app
from test_repositories import MemoryDatabase


NOW = datetime.now(timezone.utc)


class ConfigHealthApiTests(unittest.TestCase):
    def setUp(self):
        self.db = MemoryDatabase()
        self.settings = Settings(current_cycle=2027, enrollment_open=True, domain_selection_enabled=True)
        app = create_app()
        app.dependency_overrides[get_database] = lambda: self.db
        app.dependency_overrides[get_settings] = lambda: self.settings
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(get_domains_repository.cache_clear)
        self.domains = get_domains_repository(self.db)
        self.rounds = RoundsRepository(self.db)

    def activate(self, number):
        self.rounds.create_round(Round(
            cycle=2027, number=number, status=RoundStatus.ACTIVE,
            created_at=NOW, last_modified_at=NOW,
        ))

    def test_config_caches_catalog_but_refreshes_round_and_flags(self):
        self.domains.create_domain(Domain(
            code="TECH", name="Technology", created_at=NOW, last_modified_at=NOW,
        ))
        self.domains.create_subdomain(Subdomain(
            domain_code="TECH", code="WEB", name="Web Development",
            created_at=NOW, last_modified_at=NOW,
        ))
        with patch.object(self.db, "scan", wraps=self.db.scan) as scan:
            first = self.client.get("/config").json()
            self.assertEqual(first["current_cycle"], 2027)
            self.assertEqual(first["ongoing_cycle"], 2027)
            self.assertTrue(first["flags"]["enrollment_open"])
            self.assertTrue(first["flags"]["domain_selection_enabled"])
            self.assertEqual(first["domains"][0]["code"], "TECH")
            self.assertEqual(first["domains"][0]["subdomains"][0]["code"], "WEB")
            self.assertIsNone(first["active_round"])

            self.activate(1)
            self.settings.enrollment_open = False
            second = self.client.get("/config").json()
            self.assertEqual(second["active_round"]["number"], 1)
            self.assertIsNone(second["ongoing_cycle"])
            self.assertEqual(first["domains"], second["domains"])
            self.assertEqual(scan.call_count, 1)

    def test_multiple_active_rounds_return_conflict(self):
        self.activate(1)
        self.activate(2)
        response = self.client.get("/config")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "multiple_active_rounds")

    def test_cache_expiry_and_invalidation_after_write(self):
        with patch("app.db.repository.domains_repository.monotonic", return_value=100) as clock, \
                patch.object(self.db, "scan", wraps=self.db.scan) as scan:
            ttl = self.domains.CATALOG_TTL_SECONDS
            self.assertEqual(self.domains.get_catalog(), ((), ()))
            clock.return_value = 100 + ttl - 1
            self.domains.get_catalog()
            self.assertEqual(scan.call_count, 1)
            clock.return_value = 100 + ttl
            self.domains.get_catalog()
            self.assertEqual(scan.call_count, 2)
            domain = self.domains.create_domain(Domain(
                code="TECH", name="Tech", created_at=NOW, last_modified_at=NOW,
            ))
            self.assertEqual(self.domains.get_catalog(), ((domain,), ()))
            self.assertEqual(scan.call_count, 3)

    def test_concurrent_reads_share_one_scan(self):
        with patch.object(self.db, "scan", wraps=self.db.scan) as scan:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: self.domains.get_catalog(), range(12)))
            self.assertEqual(results, [((), ())] * 12)
            self.assertEqual(scan.call_count, 1)

    def test_database_errors_are_not_cached(self):
        with patch.object(self.db, "scan", side_effect=DatabaseError("unavailable")):
            self.assertEqual(self.client.get("/config").status_code, 503)
        self.assertEqual(self.client.get("/config").status_code, 200)

    def test_health_returns_ok_when_database_is_available(self):
        with patch.object(self.db, "check_connection", create=True):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})

    def test_health_returns_503_when_database_is_unavailable(self):
        with patch.object(self.db, "check_connection", create=True, side_effect=DatabaseError("unavailable")):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "database_unavailable")


if __name__ == "__main__":
    unittest.main()
