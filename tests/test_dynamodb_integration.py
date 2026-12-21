"""Exercise the repositories against an actual DynamoDB Local endpoint.

Run with DYNAMODB_TEST_ENDPOINT_URL=http://127.0.0.1:18000.
The test creates and deletes its own table.
"""

import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import boto3
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.config import Settings, get_settings
from app.db import ConditionFailedError, Database
from app.db.models import (
    Application,
    ApplicationStatus,
    Domain,
    Response,
    ResultStatus,
    Round,
    RoundResult,
    RoundStatus,
    Subdomain,
    User,
)
from app.db.repository import (
    ApplicationsRepository,
    DomainsRepository,
    ResponsesRepository,
    ResultsRepository,
    RoundsRepository,
    UsersRepository,
)
from app.dependencies import get_database
from app.main import create_app


class DynamoDBIntegrationTests(unittest.TestCase):
    def test_repositories_against_dynamodb_local(self):
        endpoint = os.getenv("DYNAMODB_TEST_ENDPOINT_URL")
        if not endpoint:
            self.skipTest("Set DYNAMODB_TEST_ENDPOINT_URL to run DynamoDB Local integration tests")
        if not endpoint.startswith(("http://127.0.0.1:", "http://localhost:")):
            self.fail("DYNAMODB_TEST_ENDPOINT_URL must point to localhost")

        table_name = f"enrollments-repositories-test-{uuid4().hex}"
        env = {
            "AWS_ACCESS_KEY_ID": "localtest",
            "AWS_SECRET_ACCESS_KEY": "localtest",
            "AWS_REGION": "us-east-1",
            "DYNAMODB_ENDPOINT_URL": endpoint,
            "DYNAMODB_TABLE_NAME": table_name,
        }
        with patch.dict(os.environ, env):
            resource = boto3.resource("dynamodb", region_name="us-east-1", endpoint_url=endpoint)
            table = resource.create_table(
                TableName=table_name,
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "PK", "AttributeType": "S"},
                    {"AttributeName": "SK", "AttributeType": "S"},
                    {"AttributeName": "GSI1PK", "AttributeType": "S"},
                    {"AttributeName": "GSI1SK", "AttributeType": "S"},
                    {"AttributeName": "GSI2PK", "AttributeType": "S"},
                    {"AttributeName": "GSI2SK", "AttributeType": "S"},
                    {"AttributeName": "GSI3PK", "AttributeType": "S"},
                    {"AttributeName": "GSI3SK", "AttributeType": "S"},
                    {"AttributeName": "GSI4PK", "AttributeType": "S"},
                    {"AttributeName": "GSI4SK", "AttributeType": "S"},
                    {"AttributeName": "GSI5PK", "AttributeType": "S"},
                    {"AttributeName": "GSI5SK", "AttributeType": "S"},
                ],
                GlobalSecondaryIndexes=[
                    {
                        "IndexName": "GSI1",
                        "KeySchema": [
                            {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                    {
                        "IndexName": "GSI2",
                        "KeySchema": [
                            {"AttributeName": "GSI2PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI2SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                    {
                        "IndexName": "GSI3",
                        "KeySchema": [
                            {"AttributeName": "GSI3PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI3SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                    {
                        "IndexName": "GSI4",
                        "KeySchema": [
                            {"AttributeName": "GSI4PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI4SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                    {
                        "IndexName": "GSI5",
                        "KeySchema": [
                            {"AttributeName": "GSI5PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI5SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            try:
                table.wait_until_exists()
                db = Database()
                rounds = RoundsRepository(db)
                results = ResultsRepository(db)
                domains = DomainsRepository(db)
                applications = ApplicationsRepository(db)
                users = UsersRepository(db)
                now = datetime(2027, 1, 1, tzinfo=timezone.utc)

                with self.assertRaises(ValueError):
                    db.query("CYCLE#2027", consistent_read=True, index_name="GSI1")

                user = User(
                    id="user-1",
                    username="apte",
                    name="Apte",
                    reg_no="25BCE2349",
                    email="apte@example.com",
                    mobile_no="9999999999",
                    firebase_uid="fb-user-1",
                    created_at=now,
                    last_modified_at=now,
                )
                preloaded_user = User(
                    id="user-2",
                    name="Preloaded",
                    reg_no="25BCE2350",
                    email="preloaded@example.com",
                    created_at=now,
                    last_modified_at=now,
                )
                users.create_user(user)
                users.create_user(preloaded_user)
                self.assertEqual(users.get_user("user-1"), user)
                self.assertEqual(users.get_user_by_firebase_uid("fb-user-1"), user)
                self.assertIsNone(users.get_user_by_firebase_uid("missing"))
                self.assertEqual(users.get_user("user-2"), preloaded_user)

                round_ = Round(
                    cycle=2027,
                    number=1,
                    status=RoundStatus.ACTIVE,
                    created_at=now,
                    last_modified_at=now,
                )
                rounds.create_round(round_)
                self.assertEqual(rounds.get_round(2027, 1), round_)
                self.assertEqual(rounds.get_rounds(2027), [round_])
                self.assertEqual(rounds.get_active_round(2027), round_)
                with self.assertRaises(ConditionFailedError):
                    rounds.create_round(round_)
                closed = round_.model_copy(update={"status": RoundStatus.CLOSED})
                rounds.update_round(closed)
                self.assertIsNone(rounds.get_active_round(2027))

                app1 = Application(
                    id="app-1",
                    user_id="user-1",
                    cycle=2027,
                    domain_code="TECH",
                    subdomain_code="CC",
                    status=ApplicationStatus.IN_PROGRESS,
                    created_at=now,
                    last_modified_at=now,
                )
                app2 = Application(
                    id="app-2",
                    user_id="user-2",
                    cycle=2027,
                    domain_code="DESIGN",
                    subdomain_code="UI",
                    status=ApplicationStatus.ACCEPTED,
                    created_at=now,
                    last_modified_at=now,
                )
                applications.create_application(app1)
                applications.create_application(app2)
                self.assertEqual(len(applications.get_applications_by_cycle(2027)), 2)
                self.assertEqual(applications.get_applications_by_domain(2027, "TECH", "CC"), [app1])
                self.assertEqual(applications.get_applications_by_domain(2027, subdomain_code="UI"), [app2])
                self.assertEqual(
                    applications.get_applications_by_status(2027, ApplicationStatus.ACCEPTED),
                    [app2],
                )
                app1_accepted = applications.update_application_status(
                    "user-1", 2027, "app-1", ApplicationStatus.ACCEPTED
                )
                self.assertEqual(
                    len(applications.get_applications_by_status(2027, ApplicationStatus.ACCEPTED)),
                    2,
                )
                app1_moved = applications.update_application_selection(
                    "user-1", 2027, "app-1", domain_code="MGMT", subdomain_code="OPS"
                )
                self.assertEqual(app1_moved.status, app1_accepted.status)
                self.assertEqual(applications.get_applications_by_domain(2027, "TECH"), [])
                self.assertEqual(
                    applications.get_applications_by_domain(2027, "MGMT", "OPS"),
                    [app1_moved],
                )

                result = RoundResult(
                    cycle=2027,
                    round_number=1,
                    application_id="app-1",
                    score=3.5,
                    status=ResultStatus.QUALIFIED,
                    created_at=now,
                    last_modified_at=now,
                )
                results.create_result(result, user_id="user-1")
                self.assertEqual(results.get_result(2027, 1, "app-1"), result)
                self.assertEqual(results.get_results_for_round(2027, 1), [result])
                self.assertEqual(results.get_results_for_application(2027, "app-1"), [result])
                revised = result.model_copy(update={"score": 4.0})
                results.update_result(revised, user_id="user-1")
                self.assertEqual(results.get_result(2027, 1, "app-1"), revised)

                higher = result.model_copy(update={"application_id": "app-2", "score": 9.5})
                results.create_result(higher, user_id="user-2")
                self.assertEqual(results.get_results_for_round(2027, 1), [higher, revised])
                self.assertEqual(results.get_results_from_user("user-1"), [revised])
                self.assertEqual(results.get_results_from_user("user-1", 2027), [revised])
                self.assertEqual(results.get_results_from_user("user-1", 2028), [])
                self.assertEqual(results.get_results_from_user("missing"), [])

                domain = Domain(
                    code="TECH", name="Technology", created_at=now, last_modified_at=now
                )
                subdomain = Subdomain(
                    domain_code="TECH", code="WEB", name="Web", created_at=now, last_modified_at=now
                )
                domains.create_domain(domain)
                domains.create_subdomain(subdomain)
                self.assertEqual(domains.get_domain("TECH"), domain)
                self.assertEqual(domains.get_domains(), [domain])
                self.assertEqual(domains.get_subdomain("TECH", "WEB"), subdomain)
                self.assertEqual(domains.get_subdomains("TECH"), [subdomain])
                self.assertEqual(domains.get_subdomains(), [subdomain])
                self.assertEqual(domains.get_catalog(), ((domain,), (subdomain,)))
                renamed = subdomain.model_copy(update={"name": "Web Development"})
                domains.update_subdomain(renamed)
                self.assertEqual(domains.get_subdomain("TECH", "WEB"), renamed)
                self.assertEqual(domains.get_catalog(), ((domain,), (renamed,)))
                self._check_response_readback(db, user)
                self._check_application_withdrawal(db, user)
            finally:
                table.delete()

    def _check_response_readback(self, db: Database, user: User) -> None:
        """Read a finalized application's answers, scoped to one round and owner."""
        now = datetime.now(timezone.utc)
        RoundsRepository(db).create_round(Round(
            cycle=2027, number=2, status=RoundStatus.CLOSED,
            created_at=now, last_modified_at=now,
        ))
        responses = ResponsesRepository(db, ApplicationsRepository(db))
        for round_no, app_id, question_id in (
            (2, "app-1", "proj-2"),
            (2, "app-1", "proj-1"),
            (1, "app-1", "quiz"),
            (2, "app-2", "other-user"),
        ):
            responses.create_response(Response(
                cycle=2027, round_number=round_no, application_id=app_id,
                id=question_id, response=question_id, created_at=now, last_modified_at=now,
            ))
        responses.update_response(2027, 2, "app-1", "proj-1", "edited")
        app = create_app()
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_settings] = lambda: Settings(current_cycle=2027)
        app.dependency_overrides[get_current_user] = lambda: user
        client = TestClient(app)
        self.addCleanup(client.close)
        result = client.get("/applications/app-1/rounds/2/responses")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            [(item["question_id"], item["response"]) for item in result.json()],
            [("proj-1", "edited"), ("proj-2", "proj-2")],
        )
        self.assertEqual(client.get("/applications/app-2/rounds/2/responses").status_code, 404)
        self.assertEqual(client.get("/applications/app-1/rounds/1/responses").status_code, 403)

    def _check_application_withdrawal(self, db: Database, user: User) -> None:
        """Exercise HTTP withdrawal and its conditional writes against DynamoDB."""
        app = create_app()
        settings = Settings(current_cycle=2027, enrollment_open=True, domain_selection_enabled=True)
        app.dependency_overrides[get_database] = lambda: db
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_current_user] = lambda: user
        client = TestClient(app)
        applications = ApplicationsRepository(db)
        payload = {"domain": "TECH", "subdomain": "WEB"}

        created = client.post("/applications", json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["id"]
        endpoint = f"/applications/{application_id}"
        snapshot = applications.get_application(user.id, 2027, application_id)
        self.assertIsNotNone(snapshot)
        response = client.delete(endpoint)
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")
        self.assertIsNone(applications.get_application(user.id, 2027, application_id))
        self.assertEqual(applications.get_applications_by_domain(2027, "TECH", "WEB"), [])
        self.assertEqual(client.delete(endpoint).status_code, 404)
        with self.assertRaises(ConditionFailedError):
            applications.mark_activity_started(user.id, 2027, application_id)

        # Re-selection is allowed, but a subsequently started operation must
        # defeat deletion even when the caller holds a pre-start snapshot.
        self.assertEqual(client.post("/applications", json=payload).status_code, 201)
        snapshot = applications.get_application(user.id, 2027, application_id)
        applications.mark_activity_started(user.id, 2027, application_id)
        with self.assertRaises(ConditionFailedError):
            applications.delete_unstarted_application(snapshot)
        self.assertEqual(client.delete(endpoint).status_code, 409)


if __name__ == "__main__":
    unittest.main()
