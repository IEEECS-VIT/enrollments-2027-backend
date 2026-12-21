"""Regression tests for the backend security audit fixes."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from app.applications.schemas import CreateApplicationRequest
from app.applications.service import InvalidApplication, create_application
from app.auth import firebase as fb
from app.auth.dependencies import FirebaseClaims, get_current_user, get_token_claims
from app.auth.schemas import RegisterRequest
from app.auth.service import RegistrationConflict, register_user
from app.config import Settings, get_settings
from app.db import DatabaseError, InvalidRequestError
from app.db.models import (
    Application,
    Domain,
    Question,
    QuestionType,
    ResultStatus,
    Round,
    RoundAttempt,
    RoundResult,
    RoundStatus,
    Subdomain,
    User,
)
from app.db.models.round_config import RoundQuestionConfig
from app.db.repository import (
    ApplicationsRepository,
    AttemptsRepository,
    ConfigRepository,
    DomainsRepository,
    QuestionsRepository,
    ResultsRepository,
    RoundQuestionConfigRepository,
    RoundsRepository,
    UsersRepository,
)
from app.dependencies import get_app_flags_cache, get_database, get_domains_repository
from app.main import create_app
from fake_db_support import evaluate_condition
from test_round_endpoints import InMemoryTestDatabase

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


def flags_row(**overrides) -> dict:
    row = {
        "PK": "APP_FLAGS", "SK": "SELF", "current_cycle": 2027, "published_rounds": "",
        "quiz_grace_seconds": 15, "enrollment_open": True, "domain_selection_enabled": True,
        "created_at": NOW, "last_modified_at": NOW,
    }
    row.update(overrides)
    return row


def student(user_id="u1", **overrides) -> User:
    values = dict(
        id=user_id, username=f"user_{user_id}", name="Student", reg_no="25BCE2349",
        email=f"{user_id}@vitstudent.ac.in", mobile_no="9876543210",
        created_at=NOW, last_modified_at=NOW,
    )
    values.update(overrides)
    return User(**values)


class ApiDatabase(InMemoryTestDatabase):
    """Adds the catalog scan used by ``/config``."""

    def scan(self, filter_condition=None, limit=None):
        items = self.from_dynamo(list(self.items.values()))
        return [i for i in items if filter_condition is None or evaluate_condition(i, filter_condition)]


class ApiCase(unittest.TestCase):
    """An app wired to an in-memory database, with the flags row applied per request."""

    def setUp(self):
        get_app_flags_cache.cache_clear()
        get_domains_repository.cache_clear()
        self.addCleanup(get_app_flags_cache.cache_clear)
        self.addCleanup(get_domains_repository.cache_clear)
        self.db = ApiDatabase()
        self.settings = Settings(_env_file=None, current_cycle=2027, app_flags_cache_seconds=0)
        self.user = student()
        with patch("app.main.init_firebase"):
            self.app = create_app()
        self.app.dependency_overrides[get_database] = lambda: self.db
        self.app.dependency_overrides[get_settings] = lambda: self.settings
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.apps = ApplicationsRepository(self.db)
        self.rounds = RoundsRepository(self.db)
        self.results = ResultsRepository(self.db)
        self.questions = QuestionsRepository(self.db)
        self.attempts = AttemptsRepository(self.db)

    def set_flags(self, **overrides):
        self.db.put_item(flags_row(**overrides))

    def add_application(self, app_id, domain="TECH", subdomain="CC", user_id="u1"):
        return self.apps.create_application(Application(
            id=app_id, user_id=user_id, cycle=2027, domain_code=domain, subdomain_code=subdomain,
            created_at=NOW, last_modified_at=NOW,
        ))

    def add_round(self, number, status=RoundStatus.ACTIVE):
        self.rounds.create_round(Round(cycle=2027, number=number, status=status,
                                       created_at=NOW, last_modified_at=NOW))

    def add_result(self, app_id, status, number=1, user_id="u1"):
        self.results.create_result(RoundResult(
            cycle=2027, round_number=number, application_id=app_id, score=5,
            status=status, created_at=NOW, last_modified_at=NOW,
        ), user_id)


class AppFlagsTests(ApiCase):
    """Item 1: admin flag changes apply without a restart."""

    def test_flags_row_applies_per_request_without_mutating_settings(self):
        self.set_flags(enrollment_open=False, domain_selection_enabled=False, current_cycle=2028)
        body = self.client.get("/config").json()
        self.assertEqual(body["current_cycle"], 2028)
        self.assertFalse(body["flags"]["enrollment_open"])
        self.assertIsNone(body["ongoing_cycle"])
        self.assertTrue(self.settings.enrollment_open)
        self.assertEqual(self.settings.current_cycle, 2027)

        self.set_flags(enrollment_open=True)
        self.assertTrue(self.client.get("/config").json()["flags"]["enrollment_open"])

    def test_closing_enrollment_in_admin_blocks_new_applications(self):
        DomainsRepository(self.db).create_domain(Domain(code="TECH", name="Tech", created_at=NOW, last_modified_at=NOW))
        DomainsRepository(self.db).create_subdomain(Subdomain(domain_code="TECH", code="CC", name="CC",
                                                              created_at=NOW, last_modified_at=NOW))
        self.set_flags(enrollment_open=False)
        response = self.client.post("/applications", json={"domain": "TECH", "subdomain": "CC"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "enrollment_closed")

    def test_cached_for_configured_time(self):
        self.settings.app_flags_cache_seconds = 10
        self.set_flags(enrollment_open=False)
        with patch("app.flags.monotonic", return_value=100.0) as clock:
            self.assertFalse(self.client.get("/config").json()["flags"]["enrollment_open"])
            self.set_flags(enrollment_open=True)
            clock.return_value = 109.0
            self.assertFalse(self.client.get("/config").json()["flags"]["enrollment_open"])
            clock.return_value = 110.0
            self.assertTrue(self.client.get("/config").json()["flags"]["enrollment_open"])

    def test_fails_closed_until_first_read_then_keeps_last_good_flags(self):
        with patch.object(ConfigRepository, "get_app_flags", side_effect=DatabaseError("down")):
            response = self.client.get("/config")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "database_unavailable")

        self.set_flags(enrollment_open=False)
        self.assertFalse(self.client.get("/config").json()["flags"]["enrollment_open"])
        with patch.object(ConfigRepository, "get_app_flags", side_effect=DatabaseError("down")):
            response = self.client.get("/config")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["flags"]["enrollment_open"])

    def test_repository_reads_row_with_table_keys_and_rejects_bad_rows(self):
        self.set_flags(published_rounds="1,2")
        self.assertEqual(ConfigRepository(self.db).get_app_flags().published_rounds, "1,2")
        self.set_flags(current_cycle="not-a-year")
        with self.assertRaises(DatabaseError):
            ConfigRepository(self.db).get_app_flags()


class PendingAndPublicationTests(ApiCase):
    """Items 2 and 3: pending results and unpublished decisions stay hidden."""

    def setUp(self):
        super().setUp()
        self.add_application("app-1")
        self.add_round(1, RoundStatus.CLOSED)
        self.add_round(2, RoundStatus.ACTIVE)
        self.questions.create_question(Question(
            id="proj-1", cycle=2027, round_number=2, subdomain_code="CC",
            type=QuestionType.SUBJECTIVE, question="Repo link", created_at=NOW, last_modified_at=NOW,
        ))

    def round_states(self):
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 200, response.text)
        return [(r["state"], r["result"]) for r in response.json()["applications"][0]["rounds"]]

    def test_admin_result_row_with_pending_status_and_extra_fields_is_read(self):
        self.db.put_item({
            "PK": "CYCLE#2027#ROUND#01", "SK": "RESULT#app-1", "score": 7, "status": "pending",
            "written_score": 3.5, "mcq_score": 4, "user_id": "u1",
            "created_at": NOW, "last_modified_at": NOW,
        })
        self.assertIs(self.results.get_result(2027, 1, "app-1").status, ResultStatus.PENDING)

    def test_pending_result_is_not_a_decision(self):
        self.add_result("app-1", ResultStatus.PENDING)
        for published in ("", "1"):
            with self.subTest(published=published):
                self.set_flags(published_rounds=published)
                self.assertEqual(self.round_states(), [("awaiting_result", None), ("locked", None)])
                result = self.client.get("/applications/app-1/rounds/1/result")
                self.assertEqual(result.json(), {"published": False, "result": None})
                attempt = self.client.post("/applications/app-1/rounds/2/attempt")
                self.assertEqual(attempt.status_code, 403)
                self.assertEqual(attempt.json()["detail"], "previous_round_not_qualified")

    def test_unpublished_decision_gives_identical_responses(self):
        observed = []
        for status in (ResultStatus.QUALIFIED, ResultStatus.DISQUALIFIED):
            self.add_result("app-1", status) if status is ResultStatus.QUALIFIED else \
                self.results.update_result(RoundResult(
                    cycle=2027, round_number=1, application_id="app-1", score=5, status=status,
                    created_at=NOW, last_modified_at=NOW,
                ), "u1")
            attempt = self.client.post("/applications/app-1/rounds/2/attempt")
            observed.append((self.round_states(), attempt.status_code, attempt.json()))
        self.assertEqual(observed[0], observed[1])
        self.assertEqual(observed[0][1], 403)

        self.set_flags(published_rounds="1")
        self.assertEqual(self.round_states()[1][0], "locked")  # disqualified, now published
        self.results.update_result(RoundResult(
            cycle=2027, round_number=1, application_id="app-1", score=5,
            status=ResultStatus.QUALIFIED, created_at=NOW, last_modified_at=NOW,
        ), "u1")
        self.assertEqual(self.round_states()[1][0], "available")
        self.assertEqual(self.client.post("/applications/app-1/rounds/2/attempt").status_code, 200)


class RequestLimitTests(ApiCase):
    """Item 4: bounded inputs, and database errors never become a 500."""

    def setUp(self):
        super().setUp()
        self.add_application("app-1")
        self.add_round(1)

    def test_oversized_fields_and_ids_are_rejected(self):
        respond = "/applications/app-1/rounds/1/respond"
        for body in ({"question_id": "q" * 129, "response": "a"},
                     {"question_id": "q1", "response": "a" * 5001}):
            self.assertEqual(self.client.post(respond, json=body).status_code, 422)
        self.assertEqual(self.client.post(f"/applications/{'x' * 129}/rounds/1/attempt").status_code, 422)
        self.assertEqual(self.client.post("/applications/app-1/rounds/100/attempt").status_code, 422)
        self.assertEqual(self.client.delete(f"/applications/{'x' * 129}").status_code, 422)
        self.assertEqual(self.client.post("/applications", json={"domain": "T" * 129, "subdomain": "CC"}).status_code, 422)

    def test_database_errors_map_to_4xx_or_503(self):
        with patch.object(ApplicationsRepository, "get_application", side_effect=InvalidRequestError("key too large")):
            response = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual((response.status_code, response.json()["detail"]), (400, "invalid_request"))
        with patch.object(ApplicationsRepository, "get_application", side_effect=DatabaseError("down")):
            response = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual((response.status_code, response.json()["detail"]), (503, "database_unavailable"))


class DomainLimitTests(ApiCase):
    """Item 5: two parallel creates cannot both pass the two-domain check."""

    def setUp(self):
        super().setUp()
        domains = DomainsRepository(self.db)
        for code in ("TECH", "MGMT", "DESIGN"):
            domains.create_domain(Domain(code=code, name=code, created_at=NOW, last_modified_at=NOW))
            domains.create_subdomain(Subdomain(domain_code=code, code=f"{code}1", name=code,
                                               created_at=NOW, last_modified_at=NOW))
        self.domains = domains

    def create(self, domain):
        return create_application(self.user, CreateApplicationRequest(domain=domain, subdomain=f"{domain}1"),
                                  self.settings, self.apps, self.domains)

    def stored_domains(self):
        return {a.domain_code for a in self.apps.get_applications_from_user("u1", 2027)}

    def test_concurrent_create_cannot_exceed_two_domains(self):
        self.create("TECH")
        original = ApplicationsRepository.create_application
        raced = []

        def other_request_commits_first(repository, application, **kwargs):
            # A parallel request for another domain passes its check and
            # commits between this request's check and its write.
            if not raced:
                raced.append(True)
                self.create("DESIGN")
            return original(repository, application, **kwargs)

        with patch.object(ApplicationsRepository, "create_application", other_request_commits_first):
            with self.assertRaises(InvalidApplication) as error:
                self.create("MGMT")
        self.assertEqual(str(error.exception), "domain_limit_exceeded")
        self.assertEqual(self.stored_domains(), {"TECH", "DESIGN"})

    def test_existing_applications_without_selection_record_still_count(self):
        self.add_application("legacy-1", "TECH", "TECH1")
        self.add_application("legacy-2", "MGMT", "MGMT1")
        response = self.client.post("/applications", json={"domain": "DESIGN", "subdomain": "DESIGN1"})
        self.assertEqual((response.status_code, response.json()["detail"]), (400, "domain_limit_exceeded"))

    def test_withdrawal_frees_a_domain(self):
        tech = self.client.post("/applications", json={"domain": "TECH", "subdomain": "TECH1"}).json()
        self.assertEqual(self.client.post("/applications", json={"domain": "MGMT", "subdomain": "MGMT1"}).status_code, 201)
        self.assertEqual(self.client.post("/applications", json={"domain": "DESIGN", "subdomain": "DESIGN1"}).status_code, 400)
        self.assertEqual(self.client.delete(f"/applications/{tech['id']}").status_code, 204)
        self.assertEqual(self.client.post("/applications", json={"domain": "DESIGN", "subdomain": "DESIGN1"}).status_code, 201)
        self.assertEqual(self.stored_domains(), {"MGMT", "DESIGN"})
        self.assertEqual(self.client.post("/applications", json={"domain": "MGMT", "subdomain": "MGMT1"}).status_code, 409)


class RegistrationTests(unittest.TestCase):
    """Item 6: a user holds exactly one username lock."""

    def setUp(self):
        self.db = InMemoryTestDatabase()
        self.users = UsersRepository(self.db)
        for uid, reg in (("u1", "25BCE0001"), ("u2", "25BCE0002")):
            self.users.create_user(User(id=uid, name="New", reg_no=reg, email=f"{uid}@vitstudent.ac.in",
                                        created_at=NOW, last_modified_at=NOW))

    def register(self, uid, username):
        claims = FirebaseClaims(uid=uid, email=f"{uid}@vitstudent.ac.in", name=None, picture=None,
                                sign_in_provider="google.com")
        return register_user(RegisterRequest(username=username, mobile_no="9876543210"), claims, self.users)

    def locks(self):
        return {pk: item["item"] for (pk, sk), item in self.db.items.items() if pk.startswith("UNIQUE#USERNAME#")}

    def test_registers_once_and_rejects_taken_usernames(self):
        result = self.register("u1", "alice")
        self.assertTrue(result.created)
        self.assertEqual((result.user.username, result.user.mobile_no), ("alice", "9876543210"))
        with self.assertRaises(RegistrationConflict) as error:
            self.register("u2", "alice")
        self.assertEqual(error.exception.field, "username_taken")
        self.assertIsNone(self.users.get_user("u2").username)
        self.assertEqual(self.locks(), {"UNIQUE#USERNAME#alice": "u1"})

    def test_concurrent_registration_leaves_no_extra_lock(self):
        self.register("u1", "alice")
        stale = self.users.get_user("u1").model_copy(update={"username": None, "mobile_no": None})
        fresh = self.users.get_user("u1")
        # The second request read the profile before the first one committed.
        with patch.object(UsersRepository, "get_user", side_effect=[stale, fresh]):
            result = self.register("u1", "bob")
        self.assertFalse(result.created)
        self.assertEqual(result.user.username, "alice")
        self.assertEqual(self.locks(), {"UNIQUE#USERNAME#alice": "u1"})

    def test_partial_registration_can_complete_with_its_username(self):
        self.users.update_user("u1", {"username": "alice"})
        self.assertTrue(self.register("u1", "alice").created)
        self.assertEqual(self.users.get_user("u1").mobile_no, "9876543210")


class LaterRoundRulesTests(ApiCase):
    """Item 7: rounds 2+ need the attempt, its questions and its timer."""

    def setUp(self):
        super().setUp()
        self.add_application("app-1")
        self.add_round(1, RoundStatus.CLOSED)
        self.add_round(2)
        self.add_result("app-1", ResultStatus.QUALIFIED)
        self.set_flags(published_rounds="1")
        for qid, timed in (("t1", True), ("t2", True), ("t3", True)):
            self.questions.create_question(Question(
                id=qid, cycle=2027, round_number=2, subdomain_code="CC", type=QuestionType.SUBJECTIVE,
                question=qid, timed=timed, time_seconds=60, created_at=NOW, last_modified_at=NOW,
            ))
        RoundQuestionConfigRepository(self.db).create_config(RoundQuestionConfig(
            cycle=2027, round_number=2, subdomain_code="CC", subjective_count=1,
            created_at=NOW, last_modified_at=NOW,
        ))

    def respond(self, question_id):
        return self.client.post("/applications/app-1/rounds/2/respond",
                                json={"question_id": question_id, "response": "answer"})

    def test_answer_requires_started_attempt(self):
        response = self.respond("t1")
        self.assertEqual((response.status_code, response.json()["detail"]), (403, "attempt_not_started"))

    def test_only_assigned_questions_and_only_before_deadline(self):
        attempt = self.client.post("/applications/app-1/rounds/2/attempt").json()
        [assigned] = attempt["questions"]
        other = next(q for q in ("t1", "t2", "t3") if q != assigned)
        response = self.respond(other)
        self.assertEqual((response.status_code, response.json()["detail"]), (403, "question_not_in_attempt"))

        stored = self.attempts.get_attempt(2027, 2, "app-1")
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        self.db.update_item("CYCLE#2027#ROUND#02#APPL#app-1", "ATTEMPT", {"expires_at": past})
        self.assertIsNotNone(stored)
        response = self.respond(assigned)
        self.assertEqual((response.status_code, response.json()["detail"]), (403, "attempt_expired"))

    def test_attempt_whose_questions_were_removed_serves_the_pool(self):
        self.attempts.create_attempt(RoundAttempt(
            cycle=2027, round_number=2, application_id="app-1", question_ids=["deleted"],
            started_at=datetime.now(timezone.utc), created_at=NOW, last_modified_at=NOW,
        ))
        self.assertEqual(self.respond("t2").status_code, 200)


class AuthOrderTests(unittest.TestCase):
    """Item 8: tokens the app rejects anyway never trigger a Firebase lookup."""

    def setUp(self):
        fb.clear_account_state_cache()
        self.addCleanup(fb.clear_account_state_cache)
        for target in (patch.object(fb, "init_firebase"),
                       patch.object(fb, "get_settings", return_value=Settings(_env_file=None))):
            target.start()
            self.addCleanup(target.stop)
        self.settings = Settings(_env_file=None, allowed_email_domains="vitstudent.ac.in")
        self.credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))

    def claims(self, email, provider="google.com", verified=True):
        return {"uid": email, "iat": 1_000, "email": email, "email_verified": verified,
                "firebase": {"sign_in_provider": provider}}

    def check(self, decoded):
        account = type("Account", (), {"disabled": False, "tokens_valid_after_timestamp": 0})()
        with patch.object(fb.auth, "verify_id_token", return_value=decoded), \
                patch.object(fb.auth, "get_user", return_value=account) as get_user:
            try:
                return get_token_claims(self.request, self.credentials, self.settings), get_user.call_count
            except HTTPException as exc:
                return exc.detail, get_user.call_count

    def test_policy_rejections_skip_the_account_lookup(self):
        for decoded, detail in (
            (self.claims("a@gmail.com"), "email_domain_not_allowed"),
            (self.claims("a@vitstudent.ac.in", provider="password"), "google_sign_in_required"),
            (self.claims("a@vitstudent.ac.in", verified=False), "email_not_verified"),
        ):
            with self.subTest(detail=detail):
                self.assertEqual(self.check(decoded), (detail, 0))

    def test_allowed_token_checks_the_account(self):
        claims, lookups = self.check(self.claims("a@vitstudent.ac.in"))
        self.assertEqual((claims.email, lookups), ("a@vitstudent.ac.in", 1))


class DocsTests(unittest.TestCase):
    """Item 9: no interactive docs or schema in production."""

    def status_codes(self, app_env):
        with patch("app.main.get_settings", return_value=Settings(_env_file=None, app_env=app_env)):
            client = TestClient(create_app())
        return [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")]

    def test_docs_only_outside_production(self):
        self.assertEqual(self.status_codes("production"), [404, 404, 404])
        self.assertEqual(self.status_codes("development"), [200, 200, 200])


if __name__ == "__main__":
    unittest.main()
