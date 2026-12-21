"""Per-request view of the admin-controlled ``APP_FLAGS`` row.

The admin site changes these flags at runtime. Each worker re-reads the row
at most every ``APP_FLAGS_CACHE_SECONDS`` and applies it to a copy of the
settings for each request, so the cached ``Settings`` object is never mutated.
"""

from __future__ import annotations

from threading import Lock
from time import monotonic

from app.config import Settings
from app.db import DatabaseError
from app.db.models.app_flags import AppFlags
from app.db.repository import ConfigRepository

FLAG_FIELDS = frozenset(
    {"current_cycle", "published_rounds", "quiz_grace_seconds", "enrollment_open", "domain_selection_enabled"}
)


def with_app_flags(settings: Settings, flags: AppFlags | None) -> Settings:
    """Return ``settings`` with the stored flags applied, without mutating it."""
    if flags is None:
        return settings
    return settings.model_copy(update=flags.model_dump(include=set(FLAG_FIELDS)))


class AppFlagsCache:
    """Briefly cached ``APP_FLAGS`` row for one worker process.

    If a refresh fails, the last row read successfully keeps being used. If no
    read has ever succeeded, the error propagates: the API then answers 503
    rather than silently applying the ``.env`` defaults (enrollment open).
    """

    def __init__(self, repository: ConfigRepository) -> None:
        self._repository = repository
        self._lock = Lock()
        self._loaded = False
        self._flags: AppFlags | None = None
        self._expires_at = 0.0

    def get(self, ttl_seconds: int) -> AppFlags | None:
        """Return the stored flags, or ``None`` if the row does not exist.

        Raises:
            DatabaseError: If the row has never been read successfully and
                cannot be read now.
        """
        with self._lock:
            if self._loaded and monotonic() < self._expires_at:
                return self._flags
            try:
                flags = self._repository.get_app_flags()
            except DatabaseError:
                if not self._loaded:
                    raise
                # Keep serving the last good flags; retry after the TTL.
                self._expires_at = monotonic() + ttl_seconds
                return self._flags
            self._flags, self._loaded = flags, True
            self._expires_at = monotonic() + ttl_seconds
            return flags
