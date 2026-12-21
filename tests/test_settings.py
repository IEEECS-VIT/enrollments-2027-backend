"""Check the documented defaults and browser preflight without using a developer's .env."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


class SettingsTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_example_matches_settings_defaults(self):
        example = Path(__file__).resolve().parents[1] / ".env.example"
        self.assertEqual(Settings(_env_file=example), Settings(_env_file=None))

    def preflight(self, settings, origin):
        with patch("app.main.get_settings", return_value=settings):
            client = TestClient(create_app())
        self.addCleanup(client.close)
        return client.options(
            "/applications/app-1/rounds/2/responses",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )

    @patch.dict(os.environ, {}, clear=True)
    def test_default_cors_allows_nextjs(self):
        origin = "http://localhost:3000"
        result = self.preflight(Settings(_env_file=None), origin)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["access-control-allow-origin"], origin)

    @patch.dict(os.environ, {"CORS_ORIGINS": "https://portal.example.org, https://admin.example.org"})
    def test_deployed_origins_replace_local_default(self):
        settings = Settings(_env_file=None)
        allowed = self.preflight(settings, "https://admin.example.org")
        self.assertEqual(allowed.status_code, 200)
        denied = self.preflight(settings, "http://localhost:3000")
        self.assertEqual(denied.status_code, 400)
        self.assertNotIn("access-control-allow-origin", denied.headers)
