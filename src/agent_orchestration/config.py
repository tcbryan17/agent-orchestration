"""Runtime settings, read from the environment (and a local `.env` file, which is gitignored)."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Optional so tests and CI run without a key. Code that calls the API must fail fast when
    # it is None. SecretStr keeps the value out of logs and reprs; call .get_secret_value()
    # only at the point of use.
    openrouter_api_key: SecretStr | None = None

    # Data sources. SEC requires "Name contact-email" in the User-Agent; we use a project alias.
    # It isn't secret, but it's still contact info, so it lives in .env rather than the code.
    sec_user_agent: str | None = None
    companies_house_api_key: SecretStr | None = None

    # Haiku-first policy (docs/decisions/0002): every agent starts on Haiku and is upgraded
    # individually only when an eval shows the cheaper model is the bottleneck.
    default_model: str = "anthropic/claude-haiku-5.5"

    # --- Phase 6: API, storage and hardening (docs/decisions/0005) ---
    # Postgres for run history. None means an in-memory store (runs vanish on restart), which
    # is what tests and a first local try use. Secret: the URL holds the password.
    database_url: SecretStr | None = None
    # A different role for the retention job, because the app role cannot DELETE (ADR 0005).
    retention_database_url: SecretStr | None = None
    # Bearer token that lets an allowlisted visitor send free-text tasks. None disables them.
    run_api_token: SecretStr | None = None
    # Bearer token for approving a run. None disables approvals (503).
    admin_token: SecretStr | None = None
    # The name recorded as the approver. The token proves who; this is how they appear.
    approver_name: str = "owner"
    # Comma-separated browser origins allowed to call the API (the portfolio site).
    cors_origins: str = "https://tcbryan17.github.io"
    # Swagger UI and ReDoc are off unless this is true (local development only).
    api_docs: bool = False
    max_body_bytes: int = 8 * 1024
    max_task_chars: int = 2_000
    # RATE_LIMITS: how much of the demo one visitor and one day may use. Options:
    # strict (2 runs/hour/IP, $2/day) / balanced (5 runs/hour/IP, $5/day) / open (20, $20).
    # Default: balanced, because a run costs at most the $0.50 Limits cap, so $5/day is ten
    # worst-case runs. The OpenRouter key's spend limit is the backstop.
    rate_limit_runs_per_hour: int = 5
    daily_spend_cap_usd: float = 5.0
    # How many proxies sit in front of the app (Fly: 1). 0 means trust only the TCP peer.
    trusted_proxy_hops: int = 0
    # Runs in flight at once (a worker thread each). More are refused with 503.
    max_active_runs: int = 4
    max_event_streams: int = Field(default=64, ge=1)
    # RETENTION: how long run history is kept. Options: 7 days / 30 days / 90 days.
    # Default: 30 days, because the demo only needs recent runs and task text may hold personal
    # data (storage limitation, GDPR Art. 5(1)(e)). Purge with scripts/purge_runs.py.
    retention_days: int = 30
    demo_tasks_path: Path = Path(__file__).resolve().parents[2] / "demo_tasks.toml"
    edgar_cache_dir: Path = Path(".cache/edgar")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
