"""Persistence for per (cycle, round, subdomain) question configuration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from boto3.dynamodb.conditions import Attr

from ..db import Database
from ..models.round_config import RoundQuestionConfig


class RoundQuestionConfigRepository:
    """Repository for managing per-round question composition configuration.

    Uses the single-table item layout:
        - ``PK``: ``CYCLE#<cycle>#ROUND#<nn>``
        - ``SK``: ``SUBDOMAIN#<code>``

    Attributes:
        db: Shared ``Database`` wrapper provided via dependency injection.

    Notes:
        Supports querying all subdomain configs for a round via
        ``query(CYCLE#<cycle>#ROUND#<nn>, sk_begins_with="SUBDOMAIN#")``.
        Writes preserve caller-supplied timestamps.
    """

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a shared Database dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db

    @staticmethod
    def _pk(cycle: int, round_number: int) -> str:
        """Build the partition key for a round configuration group."""
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}"

    @staticmethod
    def _sk(subdomain_code: str) -> str:
        """Build the sort key for a subdomain configuration record."""
        return f"SUBDOMAIN#{subdomain_code}"

    def _to_item(self, config: RoundQuestionConfig) -> dict[str, Any]:
        """Convert a config model into an item dictionary.

        Args:
            config: Validated config model, including caller-supplied timestamps.

        Returns:
            dict[str, Any]: Item attributes; Database performs DynamoDB value serialization.
        """
        return {
            self.db.PK: self._pk(config.cycle, config.round_number),
            self.db.SK: self._sk(config.subdomain_code),
            "mcq_count": config.mcq_count,
            "subjective_count": config.subjective_count,
            "created_at": config.created_at,
            "last_modified_at": config.last_modified_at,
        }

    def _from_item(self, item: dict[str, Any]) -> RoundQuestionConfig:
        """Convert a stored item into a validated model.

        Args:
            item: Raw item dictionary returned by the Database wrapper.

        Returns:
            RoundQuestionConfig: Validated model.

        Raises:
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.from_dynamo(item)
        pk = item[self.db.PK]
        sk = item[self.db.SK]
        if not isinstance(pk, str) or not pk.startswith("CYCLE#"):
            raise ValueError(f"Invalid round config PK: {pk!r}")
        if not isinstance(sk, str) or not sk.startswith("SUBDOMAIN#"):
            raise ValueError(f"Invalid round config SK: {sk!r}")

        cycle_str = pk.removeprefix("CYCLE#").split("#")[0]
        round_str = pk.removeprefix("CYCLE#").split("#")[2].removeprefix("ROUND#")
        subdomain_code = sk.removeprefix("SUBDOMAIN#")

        return RoundQuestionConfig(
            cycle=int(cycle_str),
            round_number=int(round_str),
            subdomain_code=subdomain_code,
            mcq_count=item["mcq_count"],
            subjective_count=item["subjective_count"],
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def get_config(
        self, cycle: int, round_number: int, subdomain_code: str
    ) -> RoundQuestionConfig | None:
        """Retrieve the question config for a (cycle, round, subdomain).

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.
            subdomain_code: Subdomain code without a key prefix.

        Returns:
            RoundQuestionConfig | None: Matching config, or None when no
            record exists (callers fall back to defaults).
        """
        item = self.db.get_item(
            self._pk(cycle, round_number), self._sk(subdomain_code)
        )
        return self._from_item(item) if item is not None else None

    def get_configs_for_round(
        self, cycle: int, round_number: int
    ) -> list[RoundQuestionConfig]:
        """Retrieve all subdomain configs for a given round.

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.

        Returns:
            list[RoundQuestionConfig]: Matching configs, or an empty list
            when none exist.
        """
        items = self.db.query(
            self._pk(cycle, round_number), sk_begins_with="SUBDOMAIN#"
        )
        return [self._from_item(item) for item in items]

    def create_config(self, config: RoundQuestionConfig) -> RoundQuestionConfig:
        """Persist a new config without overwriting an existing one.

        Args:
            config: Validated config model, including caller-supplied timestamps.

        Returns:
            RoundQuestionConfig: The persisted config.

        Raises:
            ConditionFailedError: If the config already exists.
            DatabaseError: If a DynamoDB operation fails.
        """
        config.created_at = datetime.now(timezone.utc)
        config.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(self._to_item(config), overwrite=False)
        return config

    def update_config(self, config: RoundQuestionConfig) -> RoundQuestionConfig:
        """Replace an existing config without creating a missing record.

        Args:
            config: Validated config model, including caller-supplied timestamps.

        Returns:
            RoundQuestionConfig: The persisted config.

        Raises:
            ConditionFailedError: If the config does not exist.
            DatabaseError: If a DynamoDB operation fails.
        """
        config.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(
            self._to_item(config), condition=Attr(self.db.PK).exists()
        )
        return config

    def delete_config(
        self, cycle: int, round_number: int, subdomain_code: str
    ) -> None:
        """Delete the config for a (cycle, round, subdomain).

        Args:
            cycle: Enrollment cycle year.
            round_number: Round number, starting at 1.
            subdomain_code: Subdomain code without a key prefix.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
        """
        self.db.delete_item(
            self._pk(cycle, round_number), self._sk(subdomain_code)
        )
