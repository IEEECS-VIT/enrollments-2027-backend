from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class Domain(BaseModel):
    """
    Represents the top-level domain (e.g. Tech, Mgmt, Design) and its details

    Attributes:
        code: Unique short identifier for the domain (e.g., "TECH").
        name: Human-readable name of the domain.
        desc: Optional description explaining the domain's purpose.
            Defaults to an empty string.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    code: str = Field(min_length=1)
    name: str
    desc: str = ""

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )


class Subdomain(BaseModel):
    """
    Represents the subdomain (e.g. CC, Web, App) within a parent domain and its details

    Attributes:
        domain_code: Code of the parent domain to which this subdomain belongs (e.g., "TECH").
        code: Unique short identifier for the subdomain (e.g., "CC").
        name: Human-readable name of the subdomain (e.g., "Competitive Coding").
        desc: Optional description of the subdomain.
            Defaults to an empty string.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    domain_code: str = Field(min_length=1)
    code: str = Field(min_length=1)
    name: str
    desc: str = ""

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
