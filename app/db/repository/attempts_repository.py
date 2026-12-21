"""Repository layer for round attempt persistence in DynamoDB."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import Database
from ..models import RoundAttempt


class AttemptsRepository:
    """Repository for managing ``RoundAttempt`` records in DynamoDB.

    Uses the single-table item layout:
        - ``PK``: ``CYCLE#<cycle>#ROUND#<number:02d>#APPL#<application_id>``
        - ``SK``: ``ATTEMPT``

    Attributes:
        db: Shared ``Database`` wrapper provided via dependency injection.
    """

    ATTEMPT_SK = "ATTEMPT"

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a shared ``Database`` dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db

    @staticmethod
    def _pk(cycle: int, round_number: int, application_id: str) -> str:
        """Build the DynamoDB partition key for an application's round attempt."""
        if round_number < 1:
            raise ValueError("round number must be at least 1")
        if not application_id or not application_id.strip():
            raise ValueError("application_id cannot be empty")
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}#APPL#{application_id.strip()}"

    def _to_item(self, attempt: RoundAttempt) -> dict[str, Any]:
        """Convert a ``RoundAttempt`` model into a DynamoDB item dictionary."""
        item: dict[str, Any] = {
            self.db.PK: self._pk(
                attempt.cycle, attempt.round_number, attempt.application_id
            ),
            self.db.SK: self.ATTEMPT_SK,
            "question_ids": attempt.question_ids,
            "started_at": attempt.started_at,
            "created_at": attempt.created_at,
            "last_modified_at": attempt.last_modified_at,
        }
        if attempt.expires_at is not None:
            item["expires_at"] = attempt.expires_at
        return item

    def _from_item(
        self, item: dict[str, Any], cycle: int, round_number: int, application_id: str
    ) -> RoundAttempt:
        """Convert a raw DynamoDB item into a validated ``RoundAttempt`` model."""
        return RoundAttempt(
            cycle=cycle,
            round_number=round_number,
            application_id=application_id,
            question_ids=item["question_ids"],
            started_at=item["started_at"],
            expires_at=item.get("expires_at"),
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def create_attempt(self, attempt: RoundAttempt) -> RoundAttempt:
        """Persist a new attempt without overwriting an existing attempt.

        Args:
            attempt: Validated ``RoundAttempt`` model to store.

        Returns:
            RoundAttempt: The persisted attempt with server timestamps.

        Raises:
            ConditionFailedError: If an attempt already exists for this
                application and round.
            DatabaseError: If the DynamoDB ``PutItem`` operation fails.
        """
        now = datetime.now(timezone.utc)
        attempt.created_at = now
        attempt.last_modified_at = now
        self.db.put_item(self._to_item(attempt), overwrite=False)
        return attempt

    def get_attempt(
        self, cycle: int, round_number: int, application_id: str
    ) -> RoundAttempt | None:
        """Retrieve an existing attempt for an application and round.

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.
            application_id: Application identifier.

        Returns:
            RoundAttempt | None: Matching attempt, or ``None`` if not started.

        Raises:
            DatabaseError: If the DynamoDB ``GetItem`` operation fails.
            ValueError: If parameters or stored item fail validation.
        """
        item = self.db.get_item(
            self._pk(cycle, round_number, application_id), self.ATTEMPT_SK
        )
        if item is None:
            return None
        return self._from_item(item, cycle, round_number, application_id)
