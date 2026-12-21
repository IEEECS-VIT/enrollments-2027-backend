"""Persistence for per-application round results."""

from __future__ import annotations
from datetime import datetime, timezone
from typing import Any

from boto3.dynamodb.conditions import Attr

from ..db import Database
from ..models import RoundResult


class ResultsRepository:
    """Repository for managing ``RoundResult`` records in DynamoDB.

    Uses the single-table item layout:
        - ``PK``: ``CYCLE#<cycle>#ROUND#<number:02d>``
        - ``SK``: ``RESULT#<application_id>``
        - ``GSI3PK``: ``USER#<user_id>``
        - ``GSI3SK``: ``CYCLE#<cycle>#ROUND#<number:02d>#APPL#<application_id>``
        - ``GSI4PK``: ``CYCLE#<cycle>#ROUND#<number:02d>``
        - ``GSI4SK``: ``SCORE#<score:06.1f>#USER#<user_id>#APPL#<application_id>``

    Attributes:
        db: Shared ``Database`` wrapper provided via dependency injection.

    Notes:
        ``RoundResult`` does not store ``user_id``, so callers pass ``user_id``
        to ``create_result()`` and ``update_result()`` to keep ``GSI3`` and
        ``GSI4`` keys populated without looking up the parent application.
        Authorization and scoring belong to the service layer. ``create_result()``
        sets ``created_at`` and ``last_modified_at``, and ``update_result()``
        refreshes ``last_modified_at``.
    """

    GSI3_NAME = "GSI3"
    GSI4_NAME = "GSI4"
    GSI3_PK = "GSI3PK"
    GSI3_SK = "GSI3SK"
    GSI4_PK = "GSI4PK"
    GSI4_SK = "GSI4SK"

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a shared Database dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db

    @staticmethod
    def _pk(cycle: int, round_number: int) -> str:
        """Build the DynamoDB partition key.

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.

        Returns:
            str: Formatted DynamoDB key.

        Raises:
            ValueError: If round_number is less than 1.
        """
        if round_number < 1:
            raise ValueError("round number must be at least 1")
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}"

    @staticmethod
    def _sk(application_id: str) -> str:
        """Build the DynamoDB sort key.

        Args:
            application_id: Application identifier without a key prefix.

        Returns:
            str: Formatted DynamoDB key.

        Raises:
            ValueError: If application_id is empty.
        """
        if not application_id:
            raise ValueError("application_id cannot be empty")
        return f"RESULT#{application_id}"

    @staticmethod
    def _validate_user_id(user_id: str) -> str:
        """Validate and strip ``user_id`` used for GSI key construction."""
        if not user_id or not user_id.strip():
            raise ValueError("user_id cannot be empty")
        return user_id.strip()

    @staticmethod
    def _format_score(score: float) -> str:
        """Format score with 4 zero-padded integer digits and 1 decimal digit for GSI4 sorting."""
        rounded = round(score, 1)
        if rounded < 0 or rounded >= 10000:
            raise ValueError("score must be between 0 and 9999.9 for GSI4 sorting")
        return f"{rounded:06.1f}"

    @classmethod
    def _gsi3_pk(cls, user_id: str) -> str:
        """Build the GSI3 partition key for user result history."""
        return f"USER#{cls._validate_user_id(user_id)}"

    @staticmethod
    def _gsi3_sk(cycle: int, round_number: int, application_id: str) -> str:
        """Build the GSI3 sort key including application_id to distinguish multi-application rounds."""
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}#APPL#{application_id}"

    @classmethod
    def _gsi4_sk(cls, score: float, user_id: str, application_id: str) -> str:
        """Build the GSI4 sort key for score-ordered round leaderboards."""
        return (
            f"SCORE#{cls._format_score(score)}"
            f"#USER#{cls._validate_user_id(user_id)}"
            f"#APPL#{application_id}"
        )

    def _to_item(self, result: RoundResult, user_id: str) -> dict[str, Any]:
        """Convert a validated model into an item dictionary including GSI3 and GSI4 keys.

        Args:
            result: Validated result model, including caller-supplied timestamps.
            user_id: Identifier of the user who owns the application; passed
                separately because ``RoundResult`` does not carry ``user_id``
                and ``GSI3PK`` / ``GSI4SK`` require it.

        Returns:
            dict[str, Any]: Item attributes; Database performs DynamoDB value serialization.
        """
        clean_user_id = self._validate_user_id(user_id)
        pk = self._pk(result.cycle, result.round_number)
        return {
            self.db.PK: pk,
            self.db.SK: self._sk(result.application_id),
            "score": result.score,
            "status": result.status.value,
            "created_at": result.created_at,
            "last_modified_at": result.last_modified_at,
            self.GSI3_PK: self._gsi3_pk(clean_user_id),
            self.GSI3_SK: self._gsi3_sk(
                result.cycle, result.round_number, result.application_id
            ),
            self.GSI4_PK: pk,
            self.GSI4_SK: self._gsi4_sk(
                result.score, clean_user_id, result.application_id
            ),
        }

    def _from_item(self, item: dict[str, Any]) -> RoundResult:
        """Convert a stored item into a validated model.

        Args:
            item: Raw item dictionary returned by the Database wrapper.

        Returns:
            RoundResult: Validated model with its stored or supplied timestamps.

        Raises:
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.from_dynamo(item)
        pk, sk = item[self.db.PK], item[self.db.SK]
        if not isinstance(pk, str) or not pk.startswith("CYCLE#") or "#ROUND#" not in pk:
            raise ValueError(f"Invalid result PK: {pk!r}")
        if not isinstance(sk, str) or not sk.startswith("RESULT#"):
            raise ValueError(f"Invalid result SK: {sk!r}")
        cycle, number = pk.removeprefix("CYCLE#").split("#ROUND#", 1)
        return RoundResult(
            cycle=int(cycle),
            round_number=int(number),
            application_id=sk.removeprefix("RESULT#"),
            score=item["score"],
            status=item["status"],
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def create_result(self, result: RoundResult, user_id: str) -> RoundResult:
        """Persist a new result without overwriting an existing result.

        Args:
            result: Validated result model, including caller-supplied timestamps.
            user_id: Identifier of the user who owns ``result.application_id``.
                Passed explicitly because ``RoundResult`` does not store
                ``user_id``, while ``GSI3PK`` and ``GSI4SK`` require it for
                user history and leaderboard indexing.

        Returns:
            RoundResult: Validated model with its stored or supplied timestamps.

        Raises:
            ValueError: If ``user_id`` is empty or ``result.score`` exceeds GSI4 bounds.
            ConditionFailedError: If the record already exists.
            DatabaseError: If a DynamoDB operation fails.
        """
        now = datetime.now(timezone.utc)
        result.created_at = now
        result.last_modified_at = now
        self.db.put_item(self._to_item(result, user_id), overwrite=False)
        return result

    def get_result(
        self, cycle: int, round_number: int, application_id: str
    ) -> RoundResult | None:
        """Retrieve one application result for a cycle and round.

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.
            application_id: Application identifier without a key prefix.

        Returns:
            RoundResult | None: Matching model, or None when no record exists.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.get_item(self._pk(cycle, round_number), self._sk(application_id))
        return self._from_item(item) if item is not None else None

    def get_results_for_round(self, cycle: int, round_number: int) -> list[RoundResult]:
        """Retrieve the round leaderboard, highest score first, via ``GSI4`` (AAP7).

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.

        Returns:
            list[RoundResult]: Matching models ordered by descending ``GSI4SK``,
            or an empty list when none exist.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        items = self.db.query(
            self._pk(cycle, round_number),
            scan_forward=False,
            index_name=self.GSI4_NAME,
        )
        return [self._from_item(item) for item in items]

    def get_results_from_user(
        self, user_id: str, cycle: int | None = None
    ) -> list[RoundResult]:
        """Retrieve results across a user's applications via ``GSI3`` (UAP4 / UAP5).

        Args:
            user_id: User identifier without the ``USER#`` prefix.
            cycle: Enrollment cycle year. None includes all cycles.

        Returns:
            list[RoundResult]: Matching models ordered by ``GSI3SK``, or an
            empty list when none exist.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If ``user_id`` is empty or key parsing/validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        sk_begins_with = f"CYCLE#{cycle}#ROUND#" if cycle is not None else None
        items = self.db.query(
            self._gsi3_pk(user_id),
            sk_begins_with=sk_begins_with,
            index_name=self.GSI3_NAME,
        )
        return [self._from_item(item) for item in items]

    def get_results_for_application(
        self, cycle: int, application_id: str
    ) -> list[RoundResult]:
        """Retrieve application results across configured rounds in a cycle.

        Args:
            cycle: Enrollment cycle year.
            application_id: Application identifier without a key prefix.

        Returns:
            list[RoundResult]: Matching models, or an empty list when none exist.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.

        Notes:
            Queries configured round records, then reads one result per round.
            Rounds without a result are omitted; unconfigured rounds are not read.
        """
        rounds = self.db.query(f"CYCLE#{cycle}", sk_begins_with="ROUND#")
        results: list[RoundResult] = []
        for round_item in rounds:
            round_sk = round_item[self.db.SK]
            if not isinstance(round_sk, str) or not round_sk.startswith("ROUND#"):
                raise ValueError(f"Invalid round SK: {round_sk!r}")
            result = self.get_result(cycle, int(round_sk.removeprefix("ROUND#")), application_id)
            if result is not None:
                results.append(result)
        return results

    def update_result(self, result: RoundResult, user_id: str) -> RoundResult:
        """Replace an existing result without creating a missing record.

        Args:
            result: Validated result model, including caller-supplied timestamps.
            user_id: Identifier of the user who owns ``result.application_id``.
                Passed explicitly because ``RoundResult`` does not store
                ``user_id``, while ``GSI3PK`` and ``GSI4SK`` must be kept in
                sync when a score or result changes.

        Returns:
            RoundResult: Validated model with its stored or supplied timestamps.

        Raises:
            ValueError: If ``user_id`` is empty or ``result.score`` exceeds GSI4 bounds.
            ConditionFailedError: If the record does not exist.
            DatabaseError: If a DynamoDB operation fails.
        """
        result.last_modified_at = datetime.now(timezone.utc)

        self.db.put_item(
            self._to_item(result, user_id), condition=Attr(self.db.PK).exists()
        )
        return result
