from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    """Application settings loaded from environment variables / `.env`.

    Attributes:
        app_env (str): The application runtime environment.
            Defaults to "development".

        port (int): The port on which the application server runs.
            Defaults to 8000.

        cors_origins (str): A comma-separated list of allowed origins
            for Cross-Origin Resource Sharing (CORS).
            Defaults to "http://localhost:3000".

        firebase_project_id (str): The Firebase project identifier.
            Defaults to an empty string.

        google_application_credentials (str | None): Path to the
            Google Application Credentials JSON file.
            Defaults to None.

        firebase_credentials_json (str | None): Firebase service account
            credentials provided as a JSON string.
            Defaults to None.

        allowed_email_domains (str): A comma-separated list of email
            domains permitted for application access.
            Defaults to "vitstudent.ac.in".

        current_cycle (int): Active enrollment cycle year used across endpoints.
            Defaults to 2027.

        published_rounds (str): Comma-separated list of round numbers whose
            results are published to applicants (e.g., "1,2").
            Defaults to "".

        quiz_grace_seconds (int): Grace buffer in seconds added to timed round
            submission deadlines to tolerate network latency.
            Defaults to 15.

        threadpool_size (int): Threads per worker process for synchronous
            endpoints. Each thread holds its own DynamoDB resource.
            Defaults to 20.

        catalog_cache_seconds (int): How long each worker reuses the domain
            catalog before scanning the table again. Admin edits reach
            students within this time. Defaults to 600.

        app_flags_cache_seconds (int): How long each worker reuses the
            ``APP_FLAGS`` row (enrollment open, selection, published rounds,
            cycle, quiz grace) before reading it again. Admin changes reach
            students within this time. 0 reads it on every request.
            Defaults to 10.

        config_cache_seconds (int): How long each worker reuses the built
            ``/config`` response for the same flags. Round activation shows up
            within this time. 0 builds it on every request. Defaults to 5.

        rate_limit_enabled (bool): Apply the request rate limits below.
            Defaults to True.

        rate_limit_user_per_minute (int): Requests per minute per signed-in
            account, per worker. Defaults to 120.

        rate_limit_direct_ip_per_minute (int): Requests per minute per IP for
            traffic that does not come through the student site's relay, per
            worker. Defaults to 120.

        rate_limit_relay_ip_per_minute (int): Requests per minute per student
            IP for traffic from the relay, per worker. High because many
            students share a campus IP. Defaults to 1200.

        relay_shared_secret (str | None): Secret the student site's relay
            sends in ``X-Relay-Secret``. Only requests carrying it may set the
            client IP with ``X-Client-IP``. Unset treats all traffic as direct.
            Defaults to None.

        auth_revocation_cache_seconds (int): How long each worker trusts a
            user's Firebase revocation and disabled state before asking
            Firebase again. A revoked or disabled account keeps access for at
            most this long. 0 checks Firebase on every request. Defaults to 300.
    """

    app_env: str = "development"
    port: int = 8000

    cors_origins: str = "http://localhost:3000"

    firebase_project_id: str = ""
    google_application_credentials: str | None = None
    firebase_credentials_json: str | None = None

    allowed_email_domains: str = "vitstudent.ac.in"
    current_cycle: int = 2027
    published_rounds: str = ""
    quiz_grace_seconds: int = 15

    threadpool_size: int = Field(default=20, ge=1)
    catalog_cache_seconds: int = Field(default=600, ge=0)
    auth_revocation_cache_seconds: int = Field(default=300, ge=0)
    app_flags_cache_seconds: int = Field(default=10, ge=0)
    config_cache_seconds: int = Field(default=5, ge=0)

    rate_limit_enabled: bool = True
    rate_limit_user_per_minute: int = Field(default=120, ge=1)
    rate_limit_direct_ip_per_minute: int = Field(default=120, ge=1)
    rate_limit_relay_ip_per_minute: int = Field(default=1200, ge=1)
    relay_shared_secret: str | None = None

    enrollment_open: bool = True
    domain_selection_enabled: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_email_domain_list(self) -> list[str]:
        return [
            domain.strip().lower()
            for domain in self.allowed_email_domains.split(",")
            if domain.strip()
        ]

    @property
    def published_round_list(self) -> list[int]:
        return [
            int(round_str.strip())
            for round_str in self.published_rounds.split(",")
            if round_str.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    """
    Fetch the settings as configured in the above class
    """
    return Settings()
