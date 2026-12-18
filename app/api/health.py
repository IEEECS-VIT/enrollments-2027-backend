from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from pydantic import BaseModel

from app.db import Database, DatabaseError
from app.dependencies import get_database


class HealthResponse(BaseModel):
    status: str
    database: str


router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Check service and database health")
def health(database: Database = Depends(get_database)) -> HealthResponse:
    """Check service liveness and connectivity to the configured DynamoDB table."""
    try:
        database.check_connection()
    except DatabaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database_unavailable",
        ) from exc
    return HealthResponse(status="ok", database="ok")
