"""Persistence for the domain and subdomain catalog."""

from __future__ import annotations

from typing import Any
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from boto3.dynamodb.conditions import Attr

from ..db import Database
from ..models import Domain, Subdomain


class DomainsRepository:
    """Repository for managing ``Domain`` and ``Subdomain`` catalog records.

    Uses the single-table item layout:
        - Domain ``PK``: ``DOMAIN#<code>``
        - Domain ``SK``: ``SELF``
        - Subdomain ``PK``: ``DOMAIN#<domain_code>``
        - Subdomain ``SK``: ``SUBDOMAIN#<code>``

    Attributes:
        db: Shared ``Database`` wrapper provided via dependency injection.

    Notes:
        The catalog is shared across enrollment cycles. The service layer must
        enforce parent-domain existence and any restrictions on editing codes.
        Domain codes used in subdomain keys must not contain ``#``.
        Writes preserve caller-supplied timestamps.
    """

    CATALOG_TTL_SECONDS = 60

    @staticmethod
    def _domain_pk(code: str) -> str:
        """Build the partition key for a domain catalog record.

        Args:
            code: Domain code without a key prefix.

        Returns:
            str: Formatted DynamoDB partition key.

        Raises:
            ValueError: If the code is empty.
        """
        if not code:
            raise ValueError("domain code cannot be empty")
        return f"DOMAIN#{code}"

    def __init__(self, db: Database) -> None:
        """Initialize the repository with a shared Database dependency.

        Args:
            db: Shared DynamoDB ``Database`` instance.
        """
        self.db = db
        self._catalog_lock = Lock()
        self._catalog: tuple[tuple[Domain, ...], tuple[Subdomain, ...]] | None = None
        self._expires_at = 0.0

    def get_catalog(self) -> tuple[tuple[Domain, ...], tuple[Subdomain, ...]]:
        """Load both catalog levels with one scan per refresh, even under concurrent reads."""
        with self._catalog_lock:
            if self._catalog is None or monotonic() >= self._expires_at:
                items = self.db.scan(filter_condition=Attr(self.db.PK).begins_with("DOMAIN#"))
                domains = []
                subdomains = []
                for item in items:
                    sk = item[self.db.SK]
                    if sk == "SELF":
                        domains.append(self._from_domain_item(item))
                    elif sk.startswith("SUBDOMAIN#"):
                        subdomains.append(self._from_subdomain_item(item))
                domains.sort(key=lambda domain: domain.code)
                subdomains.sort(key=lambda sub: (sub.domain_code, sub.code))
                self._catalog = tuple(domains), tuple(subdomains)
                self._expires_at = monotonic() + self.CATALOG_TTL_SECONDS
            return self._catalog

    def _invalidate_catalog(self) -> None:
        with self._catalog_lock:
            self._catalog = None

    @staticmethod
    def _domain_sk(code: str) -> str:
        """Build the sort key for a domain catalog record.

        Args:
            code: Domain or subdomain code without a key prefix.

        Returns:
            str: Formatted DynamoDB key.

        Raises:
            ValueError: If a required code is empty.
        """
        if not code:
            raise ValueError("domain code cannot be empty")
        return "SELF"

    @staticmethod
    def _subdomain_sk(domain_code: str, code: str) -> str:
        """Build the sort key for a subdomain within its parent domain.

        Args:
            domain_code: Parent domain code without a key prefix.
            code: Domain or subdomain code without a key prefix.

        Returns:
            str: Formatted DynamoDB key.

        Raises:
            ValueError: If a required code is empty.
        """
        if not domain_code or not code:
            raise ValueError("domain and subdomain codes cannot be empty")
        return f"SUBDOMAIN#{code}"

    def _to_domain_item(self, domain: Domain) -> dict[str, Any]:
        """Convert a domain into an item dictionary.

        Args:
            domain: Validated domain model, including caller-supplied timestamps.

        Returns:
            dict[str, Any]: Item attributes; Database performs DynamoDB value serialization.
        """
        return {
            self.db.PK: self._domain_pk(domain.code),
            self.db.SK: self._domain_sk(domain.code),
            "name": domain.name,
            "desc": domain.desc,
            "created_at": domain.created_at,
            "last_modified_at": domain.last_modified_at,
        }

    def _to_subdomain_item(self, subdomain: Subdomain) -> dict[str, Any]:
        """Convert a subdomain into an item dictionary.

        Args:
            subdomain: Validated subdomain model, including caller-supplied timestamps.

        Returns:
            dict[str, Any]: Item attributes; Database performs DynamoDB value serialization.
        """
        return {
            self.db.PK: self._domain_pk(subdomain.domain_code),
            self.db.SK: self._subdomain_sk(subdomain.domain_code, subdomain.code),
            "name": subdomain.name,
            "desc": subdomain.desc,
            "created_at": subdomain.created_at,
            "last_modified_at": subdomain.last_modified_at,
        }

    def _from_domain_item(self, item: dict[str, Any]) -> Domain:
        """Convert a stored catalog item into a validated Domain.

        Args:
            item: Raw item dictionary returned by the Database wrapper.

        Returns:
            Domain: Validated model with its stored or supplied timestamps.

        Raises:
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.from_dynamo(item)
        sk = item[self.db.SK]
        pk = item[self.db.PK]
        if (
            not isinstance(pk, str)
            or not pk.startswith("DOMAIN#")
            or not isinstance(sk, str)
            or sk != "SELF"
        ):
            raise ValueError(f"Invalid domain item key: {item!r}")
        return Domain(
            code=pk.removeprefix("DOMAIN#"),
            name=item["name"],
            desc=item.get("desc", ""),
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def _from_subdomain_item(self, item: dict[str, Any]) -> Subdomain:
        """Convert a stored catalog item into a validated Subdomain.

        Args:
            item: Raw item dictionary returned by the Database wrapper.

        Returns:
            Subdomain: Validated model with its stored or supplied timestamps.

        Raises:
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.from_dynamo(item)
        sk = item[self.db.SK]
        pk = item[self.db.PK]
        if (
            not isinstance(pk, str)
            or not pk.startswith("DOMAIN#")
            or not isinstance(sk, str)
            or not sk.startswith("SUBDOMAIN#")
        ):
            raise ValueError(f"Invalid subdomain item key: {item!r}")
        domain_code = pk.removeprefix("DOMAIN#")
        code = sk.removeprefix("SUBDOMAIN#")
        return Subdomain(
            domain_code=domain_code,
            code=code,
            name=item["name"],
            desc=item.get("desc", ""),
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def create_domain(self, domain: Domain) -> Domain:
        """Persist a new domain without overwriting an existing domain.

        Args:
            domain: Validated domain model, including caller-supplied timestamps.

        Returns:
            Domain: Validated model with its stored or supplied timestamps.

        Raises:
            ConditionFailedError: If the record already exists.
            DatabaseError: If a DynamoDB operation fails.
        """
        domain.created_at = datetime.now(timezone.utc)
        domain.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(self._to_domain_item(domain), overwrite=False)
        self._invalidate_catalog()
        return domain

    def get_domain(self, code: str) -> Domain | None:
        """Retrieve a domain by its code.

        Args:
            code: Domain or subdomain code without a key prefix.

        Returns:
            Domain | None: Matching model, or None when no record exists.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.get_item(self._domain_pk(code), self._domain_sk(code))
        return self._from_domain_item(item) if item is not None else None

    def get_domains(self) -> list[Domain]:
        """Retrieve all domains in the shared catalog.

        Returns:
            list[Domain]: Matching models sorted by code, or an empty list
                when none exist.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        items = self.db.scan(
            filter_condition=Attr(self.db.PK).begins_with("DOMAIN#")
            & Attr(self.db.SK).eq("SELF")
        )
        domains = [self._from_domain_item(item) for item in items]
        return sorted(domains, key=lambda domain: domain.code)

    def update_domain(self, domain: Domain) -> Domain:
        """Replace an existing domain without creating a missing record.

        Args:
            domain: Validated domain model, including caller-supplied timestamps.

        Returns:
            Domain: Validated model with its stored or supplied timestamps.

        Raises:
            ConditionFailedError: If the record does not exist.
            DatabaseError: If a DynamoDB operation fails.
        """
        domain.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(
            self._to_domain_item(domain), condition=Attr(self.db.PK).exists()
        )
        self._invalidate_catalog()
        return domain

    def create_subdomain(self, subdomain: Subdomain) -> Subdomain:
        """Persist a new subdomain without overwriting an existing subdomain.

        Args:
            subdomain: Validated subdomain model, including caller-supplied timestamps.

        Returns:
            Subdomain: Validated model with its stored or supplied timestamps.

        Raises:
            ConditionFailedError: If the record already exists.
            DatabaseError: If a DynamoDB operation fails.
        """
        subdomain.created_at = datetime.now(timezone.utc)
        subdomain.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(self._to_subdomain_item(subdomain), overwrite=False)
        self._invalidate_catalog()
        return subdomain

    def get_subdomain(self, domain_code: str, code: str) -> Subdomain | None:
        """Retrieve a subdomain by its parent domain and code.

        Args:
            domain_code: Parent domain code without a key prefix.
            code: Domain or subdomain code without a key prefix.

        Returns:
            Subdomain | None: Matching model, or None when no record exists.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        item = self.db.get_item(self._domain_pk(domain_code), self._subdomain_sk(domain_code, code))
        return self._from_subdomain_item(item) if item is not None else None

    def get_subdomains(self, domain_code: str | None = None) -> list[Subdomain]:
        """Retrieve subdomains, optionally limited to one parent domain.

        Args:
            domain_code: Parent domain code. None lists all subdomains.

        Returns:
            list[Subdomain]: Matching models sorted by domain code, then
                code, or an empty list when none exist.

        Raises:
            DatabaseError: If a DynamoDB operation fails.
            ValueError: If key parsing or model validation fails.
            KeyError: If a stored item is missing a required attribute.
        """
        if domain_code is not None:
            items = self.db.query(self._domain_pk(domain_code), sk_begins_with="SUBDOMAIN#")
            return [self._from_subdomain_item(item) for item in items]
        items = self.db.scan(
            filter_condition=Attr(self.db.PK).begins_with("DOMAIN#")
            & Attr(self.db.SK).begins_with("SUBDOMAIN#")
        )
        subdomains = [self._from_subdomain_item(item) for item in items]
        return sorted(subdomains, key=lambda sub: (sub.domain_code, sub.code))

    def update_subdomain(self, subdomain: Subdomain) -> Subdomain:
        """Replace an existing subdomain without creating a missing record.

        Args:
            subdomain: Validated subdomain model, including caller-supplied timestamps.

        Returns:
            Subdomain: Validated model with its stored or supplied timestamps.

        Raises:
            ConditionFailedError: If the record does not exist.
            DatabaseError: If a DynamoDB operation fails.
        """
        subdomain.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(
            self._to_subdomain_item(subdomain),
            condition=Attr(self.db.PK).exists(),
        )
        self._invalidate_catalog()
        return subdomain
