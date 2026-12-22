"""Runtime configuration, read from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    host: str = "0.0.0.0"
    port: int = 8000
    # Comma-separated list of accepted API keys. Empty = auth disabled.
    api_keys: tuple[str, ...] = ()
    rate_limit_per_minute: int = 30
    cache_ttl_seconds: int = 300
    extract_timeout_seconds: float = 30.0
    upstream_timeout_seconds: float = 30.0
    # For TLS-intercepting proxies whose CA yt-dlp cannot verify.
    no_check_certificates: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        keys = tuple(
            k.strip()
            for k in os.environ.get("API_KEY", "").split(",")
            if k.strip()
        )
        return cls(
            host=os.environ.get("HOST", "0.0.0.0"),
            port=int(os.environ.get("PORT", "8000")),
            api_keys=keys,
            rate_limit_per_minute=int(
                os.environ.get("RATE_LIMIT_PER_MINUTE", "30")
            ),
            cache_ttl_seconds=int(os.environ.get("CACHE_TTL_SECONDS", "300")),
            extract_timeout_seconds=float(
                os.environ.get("EXTRACT_TIMEOUT_SECONDS", "30")
            ),
            upstream_timeout_seconds=float(
                os.environ.get("UPSTREAM_TIMEOUT_SECONDS", "30")
            ),
            no_check_certificates=os.environ.get(
                "NO_CHECK_CERTIFICATES", ""
            ).strip().lower() in ("1", "true", "yes"),
        )
