"""End-to-end API tests for round attempt, response, and result endpoints."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from boto3.dynamodb.conditions import AttributeBase, ConditionBase
from fastapi.testclient import TestClient

from app.auth.dependencies import FirebaseClaims, get_token_claims
from app.config import Settings, get_settings
from app.db import ConditionFailedError, Database, DatabaseError
from app.db.models import (
    Application,
    ApplicationStatus,
    Question,
    QuestionType,
    ResultStatus,
    Round,
    RoundResult,
    RoundStatus,
    User,
)
from app.db.repository import (
    ApplicationsRepository,
    AttemptsRepository,
    QuestionsRepository,
    ResponsesRepository,
    ResultsRepository,
    RoundsRepository,
    UsersRepository,
)
from app.dependencies import get_database
from app.main import create_app
from fake_db_support import TransactionSupport


NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


def _matches_condition(item: dict, condition: ConditionBase) -> bool:
    expr = condition.get_expression()
    op = expr["operator"]
    values = expr["values"]
    if op == "=":
        lhs, rhs = values
        if isinstance(lhs, AttributeBase):
            return item.get(lhs.name) == rhs
    if op == "AND":
        return all(_matches_condition(item, child) for child in values)
    raise NotImplementedError(f"Unsupported condition operator: {op!r}")


class InMemoryTestDatabase(TransactionSupport):
    PK = "PK"
    SK = "SK"
    to_dynamo = staticmethod(Database.to_dynamo)
    from_dynamo = staticmethod(Database.from_dynamo)

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}

    def put_item(self, item: dict, overwrite: bool = True, condition=None) -> None:
        key = (item[self.PK], item[self.SK])
        if (not overwrite and key in self.items) or (
            condition is not None and key not in self.items
        ):
            raise ConditionFailedError("Condition check failed")
        self.items[key] = self.to_dynamo(item)

    def get_item(self, pk: str, sk: str, consistent_read: bool = False) -> dict | None:
        item = self.items.get((pk, sk))
        return self.from_dynamo(item) if item is not None else None

    def update_item(self, pk: str, sk: str, updates: dict, must_exist: bool = True, condition=None) -> dict:
        key = (pk, sk)
        if must_exist and key not in self.items:
            raise ConditionFailedError("Condition check failed")
        current = dict(self.items.get(key, {self.PK: pk, self.SK: sk}))
        for field, value in updates.items():
            current[field] = self.to_dynamo(value)
        self.items[key] = current
        return self.from_dynamo(current)

    def query(
        self,
        pk: str,
        sk_eq: str | None = None,
        sk_begins_with: str | None = None,
        sk_between: tuple[str, str] | None = None,
        filter_condition=None,
        limit: int | None = None,
        scan_forward: bool = True,
        consistent_read: bool = False,
        index_name: str | None = None,
        pk_name: str | None = None,
        sk_name: str | None = None,
    ) -> list[dict]:
        if index_name is not None and consistent_read:
            raise ValueError("Strongly consistent reads are not supported on GSIs")
        pk_attr = pk_name or (f"{index_name}PK" if index_name else self.PK)
        sk_attr = sk_name or (f"{index_name}SK" if index_name else self.SK)

        matched = []
        for item in self.items.values():
            if item.get(pk_attr) != pk:
                continue
            sk_val = item.get(sk_attr)
            if sk_eq is not None and sk_val != sk_eq:
                continue
            if sk_begins_with is not None and not (
                isinstance(sk_val, str) and sk_val.startswith(sk_begins_with)
            ):
                continue
            if sk_between is not None and not (
                isinstance(sk_val, str) and sk_between[0] <= sk_val <= sk_between[1]
            ):
                continue
            matched.append(item)

        matched.sort(key=lambda item: item.get(sk_attr, ""), reverse=not scan_forward)
        decoded = self.from_dynamo(matched)
        if filter_condition is not None:
            decoded = [item for item in decoded if _matches_condition(item, filter_condition)]
        if limit is not None:
            decoded = decoded[:limit]
        return decoded


class RoundEndpointsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = InMemoryTestDatabase()
        self.settings = Settings(
            current_cycle=2027,
            published_rounds="",
            quiz_grace_seconds=15,
            firebase_project_id="test-project",
        )
        self.active_claims = FirebaseClaims(
            uid="u1",
            email="u1@vitstudent.ac.in",
            name="Student One",
            picture=None,
            sign_in_provider="google.com",
        )

        with patch("app.main.init_firebase"):
            self.app = create_app()
        self.app.dependency_overrides[get_database] = lambda: self.db
        self.app.dependency_overrides[get_settings] = lambda: self.settings
        self.app.dependency_overrides[get_token_claims] = lambda: self.active_claims
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        self.users = UsersRepository(self.db)
        self.apps = ApplicationsRepository(self.db)
        self.rounds = RoundsRepository(self.db)
        self.questions = QuestionsRepository(self.db)
        self.attempts = AttemptsRepository(self.db)
        self.responses = ResponsesRepository(self.db, self.apps)
        self.results = ResultsRepository(self.db)

        self._seed_base_data()

    def _seed_base_data(self) -> None:
        self.users.create_user(
            User(
                id="u1",
                username="student1",
                name="Student One",
                reg_no="25BCE2349",
                email="u1@vitstudent.ac.in",
                mobile_no="9876543210",
                firebase_uid="u1",
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        self.users.create_user(
            User(
                id="u_incomplete",
                name="Incomplete",
                reg_no="25BCE2350",
                email="inc@vitstudent.ac.in",
                firebase_uid="u_incomplete",
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        self.users.create_user(
            User(
                id="u2",
                username="student2",
                name="Student Two",
                reg_no="25BCE2351",
                email="u2@vitstudent.ac.in",
                mobile_no="9876543211",
                firebase_uid="u2",
                created_at=NOW,
                last_modified_at=NOW,
            )
        )

        self.apps.create_application(
            Application(
                id="app-1",
                user_id="u1",
                cycle=2027,
                domain_code="TECH",
                subdomain_code="CC",
                status=ApplicationStatus.IN_PROGRESS,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        self.apps.create_application(
            Application(
                id="app-small",
                user_id="u1",
                cycle=2027,
                domain_code="TECH",
                subdomain_code="WEB",
                status=ApplicationStatus.IN_PROGRESS,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        self.apps.create_application(
            Application(
                id="app-other",
                user_id="u2",
                cycle=2027,
                domain_code="TECH",
                subdomain_code="CC",
                status=ApplicationStatus.IN_PROGRESS,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )

        self.rounds.create_round(
            Round(
                cycle=2027,
                number=1,
                status=RoundStatus.ACTIVE,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        self.rounds.create_round(
            Round(
                cycle=2027,
                number=2,
                status=RoundStatus.DRAFT,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )

        # 15 R1 timed questions for CC
        for idx in range(1, 16):
            self.questions.create_question(
                Question(
                    id=f"q{idx:03d}",
                    cycle=2027,
                    round_number=1,
                    subdomain_code="CC",
                    type=QuestionType.MCQ,
                    question=f"Question {idx}?",
                    options={"a": "A", "b": "B", "c": "C"},
                    correct="a",
                    timed=True,
                    time_seconds=30,
                    created_at=NOW,
                    last_modified_at=NOW,
                )
            )

        # 4 R1 questions (< 10) for WEB
        for idx in range(1, 5):
            self.questions.create_question(
                Question(
                    id=f"wq{idx:03d}",
                    cycle=2027,
                    round_number=1,
                    subdomain_code="WEB",
                    type=QuestionType.MCQ,
                    question=f"Web Q {idx}?",
                    options={"a": "A", "b": "B"},
                    correct="b",
                    timed=False,
                    created_at=NOW,
                    last_modified_at=NOW,
                )
            )

        # 1 R2 untimed subjective question for CC
        self.questions.create_question(
            Question(
                id="proj-1",
                cycle=2027,
                round_number=2,
                subdomain_code="CC",
                type=QuestionType.SUBJECTIVE,
                question="Submit your GitHub repo link",
                timed=False,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )

    def test_auth_and_onboarding_guards(self) -> None:
        self.active_claims = FirebaseClaims(
            uid="unlisted",
            email="x@vitstudent.ac.in",
            name="Unlisted",
            picture=None,
            sign_in_provider="google.com",
        )
        resp = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["detail"], "not_listed")

        self.active_claims = FirebaseClaims(
            uid="u_incomplete",
            email="inc@vitstudent.ac.in",
            name="Incomplete",
            picture=None,
            sign_in_provider="google.com",
        )
        resp = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["detail"], "registration_required")

    def test_r1_attempt_draws_10_random_blocks_repeat_and_omits_correct(self) -> None:
        # Cannot access another user's application
        resp_other = self.client.post("/applications/app-other/rounds/1/attempt")
        self.assertEqual(resp_other.status_code, 404)

        resp = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(len(body["questions"]), 10)
        self.assertIsNotNone(body["started_at"])
        self.assertIsNotNone(body["expires_at"])
        for q_payload in body["questions"].values():
            self.assertNotIn("correct", q_payload)
            self.assertEqual(q_payload["type"], "mcq")
            self.assertEqual(q_payload["time_seconds"], 30)

        # Second R1 attempt is blocked with 409
        repeat = self.client.post("/applications/app-1/rounds/1/attempt")
        self.assertEqual(repeat.status_code, 409)
        self.assertEqual(repeat.json()["detail"], "attempt_already_started")

        # Pool < 10 returns all available questions
        small_resp = self.client.post("/applications/app-small/rounds/1/attempt")
        self.assertEqual(small_resp.status_code, 200)
        self.assertEqual(len(small_resp.json()["questions"]), 4)

    def test_r1_respond_validation_once_only_and_timer_with_grace(self) -> None:
        # Cannot respond before starting attempt
        pre = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": "q001", "response": "a"},
        )
        self.assertEqual(pre.status_code, 403)
        self.assertEqual(pre.json()["detail"], "attempt_not_started")

        attempt_body = self.client.post("/applications/app-1/rounds/1/attempt").json()
        assigned_ids = list(attempt_body["questions"].keys())
        unassigned_ids = [
            f"q{i:03d}" for i in range(1, 16) if f"q{i:03d}" not in assigned_ids
        ]

        # Reject question not in the drawn 10
        unassigned = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": unassigned_ids[0], "response": "a"},
        )
        self.assertEqual(unassigned.status_code, 403)
        self.assertEqual(unassigned.json()["detail"], "question_not_in_attempt")

        # Reject invalid MCQ option
        bad_opt = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[0], "response": "z"},
        )
        self.assertEqual(bad_opt.status_code, 400)
        self.assertEqual(bad_opt.json()["detail"], "invalid_mcq_option")

        # Valid submission succeeds once
        ok = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[0], "response": "a"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["response"], "a")

        # Even the owner cannot retrieve timed quiz answers.
        readback = self.client.get("/applications/app-1/rounds/1/responses")
        self.assertEqual(readback.status_code, 403)
        self.assertEqual(readback.json(), {"detail": "responses_only_available_in_round_2"})

        # Duplicate submission on same R1 question blocked
        dup = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[0], "response": "b"},
        )
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.json()["detail"], "already_answered")

        # PUT is rejected in Round 1
        put_r1 = self.client.put(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[0], "response": "b"},
        )
        self.assertEqual(put_r1.status_code, 403)
        self.assertEqual(put_r1.json()["detail"], "edit_only_allowed_in_round_2")

        # Grace buffer allows slightly overdue submissions (expires_at = 5s ago, grace = 15s)
        key = ("CYCLE#2027#ROUND#01#APPL#app-1", "ATTEMPT")
        self.db.items[key]["expires_at"] = Database.to_dynamo(
            datetime.now(timezone.utc) - timedelta(seconds=5)
        )
        within_grace = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[1], "response": "b"},
        )
        self.assertEqual(within_grace.status_code, 200)

        # Past grace buffer is rejected
        self.db.items[key]["expires_at"] = Database.to_dynamo(
            datetime.now(timezone.utc) - timedelta(seconds=20)
        )
        expired = self.client.post(
            "/applications/app-1/rounds/1/respond",
            json={"question_id": assigned_ids[2], "response": "c"},
        )
        self.assertEqual(expired.status_code, 403)
        self.assertEqual(expired.json()["detail"], "attempt_expired")

    def test_r2_qualification_multi_attempt_and_edit_until_closed(self) -> None:
        # Draft round 2 is rejected
        draft_resp = self.client.post("/applications/app-1/rounds/2/attempt")
        self.assertEqual(draft_resp.status_code, 403)
        self.assertEqual(draft_resp.json()["detail"], "round_not_active")

        # Activate round 2 without R1 qualification -> rejected
        self.rounds.update_round(
            Round(
                cycle=2027,
                number=2,
                status=RoundStatus.ACTIVE,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        unqualified = self.client.post("/applications/app-1/rounds/2/attempt")
        self.assertEqual(unqualified.status_code, 403)
        self.assertEqual(unqualified.json()["detail"], "previous_round_not_qualified")

        # Qualify R1 -> R2 attempt succeeds multiple times
        self.results.create_result(
            RoundResult(
                cycle=2027,
                round_number=1,
                application_id="app-1",
                score=9.0,
                status=ResultStatus.QUALIFIED,
                created_at=NOW,
                last_modified_at=NOW,
            ),
            user_id="u1",
        )
        # Qualification counts only once round 1 results are published.
        hidden = self.client.post("/applications/app-1/rounds/2/attempt")
        self.assertEqual(hidden.status_code, 403)
        self.assertEqual(hidden.json()["detail"], "previous_round_not_qualified")
        self.settings.published_rounds = "1"
        first = self.client.post("/applications/app-1/rounds/2/attempt")
        second = self.client.post("/applications/app-1/rounds/2/attempt")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIn("proj-1", second.json()["questions"])
        self.assertIsNone(second.json()["expires_at"])

        # PUT before POST returns 404
        missing_put = self.client.put(
            "/applications/app-1/rounds/2/respond",
            json={"question_id": "proj-1", "response": "https://github.com/a/b"},
        )
        self.assertEqual(missing_put.status_code, 404)

        # POST creates initial R2 submission; PUT updates it while preserving created_at
        created = self.client.post(
            "/applications/app-1/rounds/2/respond",
            json={"question_id": "proj-1", "response": "https://github.com/a/v1"},
        )
        self.assertEqual(created.status_code, 200)
        created_at = created.json()["created_at"]

        edited = self.client.put(
            "/applications/app-1/rounds/2/respond",
            json={"question_id": "proj-1", "response": "https://github.com/a/v2"},
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["response"], "https://github.com/a/v2")
        self.assertEqual(edited.json()["created_at"], created_at)

        # A fresh client has no browser-local receipt. The server returns the latest edit.
        path = "/applications/app-1/rounds/2/responses"
        expected = [{
            "question_id": "proj-1",
            "response": "https://github.com/a/v2",
            "created_at": created_at,
            "last_modified_at": edited.json()["last_modified_at"],
        }]
        fresh_client = TestClient(self.app)
        self.addCleanup(fresh_client.close)
        readback = fresh_client.get(path)
        self.assertEqual(readback.status_code, 200, readback.text)
        self.assertEqual(readback.json(), expected)
        self.assertIn("no-store", readback.headers["cache-control"])
        self.assertEqual(self.client.get("/applications/app-small/rounds/2/responses").json(), [])

        # Closing Round 2 locks further edits
        self.rounds.update_round(
            Round(
                cycle=2027,
                number=2,
                status=RoundStatus.CLOSED,
                created_at=NOW,
                last_modified_at=NOW,
            )
        )
        closed_edit = self.client.put(
            "/applications/app-1/rounds/2/respond",
            json={"question_id": "proj-1", "response": "https://github.com/a/v3"},
        )
        self.assertEqual(closed_edit.status_code, 403)
        self.assertEqual(closed_edit.json()["detail"], "round_not_active")
        self.assertEqual(self.client.get(path).json(), expected)

    def test_responses_require_authentication_and_onboarding(self) -> None:
        path = "/applications/app-1/rounds/2/responses"
        self.active_claims = FirebaseClaims(
            uid="u_incomplete", email="inc@vitstudent.ac.in", name="Incomplete",
            picture=None, sign_in_provider="google.com",
        )
        response = self.client.get(path)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "registration_required")
        del self.app.dependency_overrides[get_token_claims]
        self.assertEqual(self.client.get(path).status_code, 401)

    def test_responses_verify_ownership_and_round_before_reading(self) -> None:
        with patch.object(ResponsesRepository, "get_responses_from_application") as read:
            for app_id in ("app-other", "missing"):
                response = self.client.get(f"/applications/{app_id}/rounds/2/responses")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["detail"], "application_not_found")
            missing = self.client.get("/applications/app-1/rounds/3/responses")
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.json()["detail"], "round_not_found")
            self.assertEqual(self.client.get("/applications/app-1/rounds/0/responses").status_code, 422)
            self.settings.current_cycle = 2028
            self.assertEqual(self.client.get("/applications/app-1/rounds/2/responses").status_code, 404)
            read.assert_not_called()

    def test_responses_distinguish_empty_from_database_failure(self) -> None:
        path = "/applications/app-1/rounds/2/responses"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        with patch.object(self.db, "query", side_effect=DatabaseError("unavailable")):
            response = self.client.get(path)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "database_unavailable")

    def test_get_result_respects_published_flag(self) -> None:
        self.results.create_result(
            RoundResult(
                cycle=2027,
                round_number=1,
                application_id="app-1",
                score=8.5,
                status=ResultStatus.QUALIFIED,
                created_at=NOW,
                last_modified_at=NOW,
            ),
            user_id="u1",
        )

        # Before publication -> 200 OK with {"published": false, "result": null}
        unpublished = self.client.get("/applications/app-1/rounds/1/result")
        self.assertEqual(unpublished.status_code, 200)
        self.assertEqual(unpublished.json(), {"published": False, "result": None})

        # After publication -> 200 OK with {"published": true, "result": {...}}
        self.settings = Settings(
            current_cycle=2027,
            published_rounds="1",
            quiz_grace_seconds=15,
            firebase_project_id="test-project",
        )
        published = self.client.get("/applications/app-1/rounds/1/result")
        self.assertEqual(published.status_code, 200)
        body = published.json()
        self.assertTrue(body["published"])
        self.assertEqual(body["result"]["score"], 8.5)
        self.assertEqual(body["result"]["status"], "qualified")

        # Published round with no result record -> 404
        missing_res = self.client.get("/applications/app-small/rounds/1/result")
        self.assertEqual(missing_res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
