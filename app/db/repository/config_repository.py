"""Persistence for the application feature flags singleton."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from boto3.dynamodb.conditions import Attr
from pydantic import ValidationError

from ..db import Database, DatabaseError
from ..models.app_flags import AppFlags


class ConfigRepository:
    """Repository for the singleton ``APP_FLAGS`` configuration row.

    Uses the single-table item layout:
        - ``PK``: ``APP_FLAGS``
        - ``SK``: ``SELF``

    The row is assumed to always exist.
    """

    PK = "APP_FLAGS"
    SK = "SELF"

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a shared Database dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db

    def _to_item(self, flags: AppFlags) -> dict[str, Any]:
        """Convert an ``AppFlags`` model into an item dictionary.

        Args:
            flags: Validated flags model, including caller-supplied timestamps.

        Returns:
            dict[str, Any]: Item attributes; Database performs DynamoDB value serialization.
        """
        return {
            self.db.PK: self.PK,
            self.db.SK: self.SK,
            "current_cycle": flags.current_cycle,
            "published_rounds": flags.published_rounds,
            "quiz_grace_seconds": flags.quiz_grace_seconds,
            "enrollment_open": flags.enrollment_open,
            "domain_selection_enabled": flags.domain_selection_enabled,
            "created_at": flags.created_at,
            "last_modified_at": flags.last_modified_at,
        }

    def get_app_flags(self) -> AppFlags | None:
        """Retrieve the singleton application flags row.

        Returns:
            AppFlags | None: The parsed flags row, or None when the row is
            absent (callers fall back to ``.env`` defaults).

        Raises:
            DatabaseError: If the read fails or the stored row is invalid.
        """
        # Admin changes must be visible to the next read on any worker.
        item = self.db.get_item(self.PK, self.SK, consistent_read=True)
        if item is None:
            return None
        # The row also carries table keys, which are not flags.
        try:
            return AppFlags.model_validate({k: item[k] for k in AppFlags.model_fields if k in item})
        except ValidationError as exc:
            raise DatabaseError("Invalid APP_FLAGS row") from exc

    def update_app_flags(self, flags: AppFlags) -> AppFlags:
        """Replace the singleton application flags row.

        Args:
            flags: Updated flags to persist.

        Returns:
            AppFlags: The persisted flags with refreshed ``last_modified_at``.

        Raises:
            ConditionFailedError: If the row does not exist.
            DatabaseError: If a DynamoDB operation fails.
        """
        flags.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(
            self._to_item(flags), condition=Attr(self.db.PK).exists()
        )
        return flags
