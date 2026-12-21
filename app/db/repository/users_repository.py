"""Repository layer for user profile persistence in DynamoDB."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import Database
from ..models import User


class UsersRepository:
    """Repository for managing ``User`` records in DynamoDB.

    Uses the single-table item layout:
        - ``PK``: ``USER#<user_id>``
        - ``SK``: ``PROFILE``
        - ``GSI5PK``: ``FIREBASE#<firebase_uid>`` (sparse; set when ``firebase_uid`` is present)
        - ``GSI5SK``: ``PROFILE``

    Attributes:
        db: Shared ``Database`` wrapper instance provided via dependency injection.
    """

    PK_PREFIX = "USER#"
    PROFILE_SK = "PROFILE"
    GSI5_NAME = "GSI5"
    GSI5_PK = "GSI5PK"
    GSI5_SK = "GSI5SK"
    FIREBASE_PREFIX = "FIREBASE#"

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a ``Database`` dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db

    def _pk(self, user_id: str) -> str:
        """Build the DynamoDB partition key for a user ID."""
        return f"{self.PK_PREFIX}{user_id}"

    @classmethod
    def _gsi5_pk(cls, firebase_uid: str) -> str:
        """Build the GSI5 partition key for a Firebase UID."""
        clean_uid = firebase_uid.strip()
        if not clean_uid:
            raise ValueError("firebase_uid cannot be empty")
        return f"{cls.FIREBASE_PREFIX}{clean_uid}"

    def _to_item(self, user: User) -> dict[str, Any]:
        """Convert a ``User`` model into a DynamoDB item dictionary."""
        item: dict[str, Any] = {
            self.db.PK: self._pk(user.id),
            self.db.SK: self.PROFILE_SK,
            "username": user.username,
            "name": user.name,
            "reg_no": user.reg_no,
            "email": str(user.email),
            "mobile_no": user.mobile_no,
            "firebase_uid": user.firebase_uid,
            "created_at": user.created_at,
            "last_modified_at": user.last_modified_at,
        }
        # Sparse GSI5: omit string index keys when firebase_uid is None/empty so DynamoDB accepts preloaded users.
        if user.firebase_uid:
            item[self.GSI5_PK] = self._gsi5_pk(user.firebase_uid)
            item[self.GSI5_SK] = self.PROFILE_SK
        return item

    def _from_item(self, item: dict[str, Any]) -> User:
        """Convert a raw DynamoDB item dictionary into a validated ``User`` model.

        Args:
            item: Raw dictionary returned by ``Database`` operations.

        Returns:
            User: Validated ``User`` instance.

        Raises:
            ValueError: If the item's ``PK`` does not match ``USER#<id>`` or
                attribute validation fails.
        """
        pk = item[self.db.PK]
        if not isinstance(pk, str) or not pk.startswith(self.PK_PREFIX):
            raise ValueError(f"Invalid user PK format: {pk!r}")

        return User(
            id=pk.removeprefix(self.PK_PREFIX),
            username=item.get("username"),
            name=item["name"],
            reg_no=item["reg_no"],
            email=item["email"],
            mobile_no=item.get("mobile_no"),
            firebase_uid=item.get("firebase_uid"),
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def create_user(self, user: User) -> User:
        """Persist a new user profile without overwriting an existing user.

        The caller is responsible for assigning ``user.id`` prior to calling
        this method.

        Args:
            user: Validated ``User`` model to insert.

        Returns:
            User: The persisted ``User`` model.

        Raises:
            ConditionFailedError: If a profile with the same ``user.id`` already exists.
            DatabaseError: If the DynamoDB ``PutItem`` operation fails.
        """
        now = datetime.now(timezone.utc)
        user.created_at = now
        user.last_modified_at = now

        self.db.put_item(self._to_item(user), overwrite=False)
        return user

    def get_user(self, user_id: str) -> User | None:
        """Retrieve a user profile by user ID (Access Pattern UAP1).

        Args:
            user_id: Unique user identifier (without the ``USER#`` prefix).

        Returns:
            User | None: The matching ``User`` model, or ``None`` if not found.

        Raises:
            DatabaseError: If the DynamoDB ``GetItem`` operation fails.
            ValueError: If the stored item has an invalid format.
        """
        item = self.db.get_item(self._pk(user_id), self.PROFILE_SK)
        return self._from_item(item) if item is not None else None

    def get_user_by_firebase_uid(self, firebase_uid: str) -> User | None:
        """Retrieve a user profile by its Firebase authentication UID via ``GSI5``.

        Args:
            firebase_uid: Firebase UID associated with the user.

        Returns:
            User | None: The matching ``User`` model, or ``None`` if not found.

        Raises:
            ValueError: If ``firebase_uid`` is empty or the stored item has an invalid format.
            DatabaseError: If the DynamoDB ``Query`` operation fails.
        """
        items = self.db.query(
            self._gsi5_pk(firebase_uid),
            sk_eq=self.PROFILE_SK,
            limit=1,
            index_name=self.GSI5_NAME,
        )
        return self._from_item(items[0]) if items else None

    def update_user(self, user_id: str, updates: dict[str, Any]) -> User:
        """Update fields on an existing pre-loaded profile."""
        updates["last_modified_at"] = datetime.now(timezone.utc)
        self.db.update_item(
            self._pk(user_id),
            self.PROFILE_SK,
            updates,
            must_exist=True,
        )
        return self.get_user(user_id)

