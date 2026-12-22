"""Runtime configuration, read from environment variables.

A ``.env`` file in the working directory is loaded first (real
environment variables win), so the documented ``cp .env.example .env``
quickstart actually takes effect instead of silently running with
defaults such as auth disabled.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _parse_int(name: str, raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _parse_float(name: str, raw: str) -> float:
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def _parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


@dataclass(frozen=True)
class Settings:
    host: str = "0.0.0.0"
    port: int = 8000
    # Comma-separated list of accepted API keys. Empty = auth disabled.
    api_keys: tuple[str, ...] = ()
    rate_limit_per_minute: int = 30
    # Failed-auth attempts allowed per IP per minute before 429s.
    auth_failure_limit_per_minute: int = 10
    cache_ttl_seconds: int = 300
    cache_max_entries: int = 512
    negative_cache_ttl_seconds: int = 60
    extract_timeout_seconds: float = 30.0
    extractor_max_concurrency: int = 4
    upstream_timeout_seconds: float = 30.0
    # Concurrent /api/stream responses, globally and per identity.
    max_concurrent_streams: int = 4
    max_concurrent_streams_per_identity: int = 2
    # Per-stream caps; 0 disables. Streams exceeding a cap are cut off.
    max_stream_seconds: float = 0.0
    max_stream_bytes: int = 0
    # For TLS-intercepting proxies whose CA yt-dlp cannot verify.
    no_check_certificates: bool = False
    # FastAPI /docs etc. Off by default so they are not exposed
    # unauthenticated alongside the API.
    enable_docs: bool = False

    def __post_init__(self) -> None:
        checks = [
            ("PORT", 1 <= self.port <= 65535, "must be between 1 and 65535"),
            ("RATE_LIMIT_PER_MINUTE", self.rate_limit_per_minute >= 1,
             "must be at least 1"),
            ("AUTH_FAILURE_LIMIT_PER_MINUTE",
             self.auth_failure_limit_per_minute >= 1, "must be at least 1"),
            ("CACHE_TTL_SECONDS", self.cache_ttl_seconds >= 0,
             "must not be negative"),
            ("CACHE_MAX_ENTRIES", self.cache_max_entries >= 0,
             "must not be negative"),
            ("NEGATIVE_CACHE_TTL_SECONDS",
             self.negative_cache_ttl_seconds >= 0, "must not be negative"),
            ("EXTRACT_TIMEOUT_SECONDS", self.extract_timeout_seconds > 0,
             "must be positive"),
            ("EXTRACTOR_MAX_CONCURRENCY", self.extractor_max_concurrency >= 1,
             "must be at least 1"),
            ("UPSTREAM_TIMEOUT_SECONDS", self.upstream_timeout_seconds > 0,
             "must be positive"),
            ("MAX_CONCURRENT_STREAMS", self.max_concurrent_streams >= 1,
             "must be at least 1"),
            ("MAX_CONCURRENT_STREAMS_PER_IDENTITY",
             self.max_concurrent_streams_per_identity >= 1,
             "must be at least 1"),
            ("MAX_STREAM_SECONDS", self.max_stream_seconds >= 0,
             "must not be negative"),
            ("MAX_STREAM_BYTES", self.max_stream_bytes >= 0,
             "must not be negative"),
        ]
        for name, ok, message in checks:
            if not ok:
                raise ValueError(f"{name} {message}")

    @classmethod
    def from_env(cls, *, load_env_file: bool = True) -> "Settings":
        if load_env_file:
            try:
                from dotenv import load_dotenv
            except ImportError:  # pragma: no cover - dotenv is a dependency
                pass
            else:
                # Explicit path: load_dotenv() alone searches from
                # the caller's file, not the working directory.
                load_dotenv(Path.cwd() / ".env", override=False)
        env = os.environ
        keys = tuple(
            k.strip() for k in env.get("API_KEY", "").split(",") if k.strip()
        )
        return cls(
            host=env.get("HOST", "0.0.0.0"),
            port=_parse_int("PORT", env.get("PORT", "8000")),
            api_keys=keys,
            rate_limit_per_minute=_parse_int(
                "RATE_LIMIT_PER_MINUTE", env.get("RATE_LIMIT_PER_MINUTE", "30")
            ),
            auth_failure_limit_per_minute=_parse_int(
                "AUTH_FAILURE_LIMIT_PER_MINUTE",
                env.get("AUTH_FAILURE_LIMIT_PER_MINUTE", "10"),
            ),
            cache_ttl_seconds=_parse_int(
                "CACHE_TTL_SECONDS", env.get("CACHE_TTL_SECONDS", "300")
            ),
            cache_max_entries=_parse_int(
                "CACHE_MAX_ENTRIES", env.get("CACHE_MAX_ENTRIES", "512")
            ),
            negative_cache_ttl_seconds=_parse_int(
                "NEGATIVE_CACHE_TTL_SECONDS",
                env.get("NEGATIVE_CACHE_TTL_SECONDS", "60"),
            ),
            extract_timeout_seconds=_parse_float(
                "EXTRACT_TIMEOUT_SECONDS",
                env.get("EXTRACT_TIMEOUT_SECONDS", "30"),
            ),
            extractor_max_concurrency=_parse_int(
                "EXTRACTOR_MAX_CONCURRENCY",
                env.get("EXTRACTOR_MAX_CONCURRENCY", "4"),
            ),
            upstream_timeout_seconds=_parse_float(
                "UPSTREAM_TIMEOUT_SECONDS",
                env.get("UPSTREAM_TIMEOUT_SECONDS", "30"),
            ),
            max_concurrent_streams=_parse_int(
                "MAX_CONCURRENT_STREAMS",
                env.get("MAX_CONCURRENT_STREAMS", "4"),
            ),
            max_concurrent_streams_per_identity=_parse_int(
                "MAX_CONCURRENT_STREAMS_PER_IDENTITY",
                env.get("MAX_CONCURRENT_STREAMS_PER_IDENTITY", "2"),
            ),
            max_stream_seconds=_parse_float(
                "MAX_STREAM_SECONDS", env.get("MAX_STREAM_SECONDS", "0")
            ),
            max_stream_bytes=_parse_int(
                "MAX_STREAM_BYTES", env.get("MAX_STREAM_BYTES", "0")
            ),
            no_check_certificates=_parse_bool(
                "NO_CHECK_CERTIFICATES", env.get("NO_CHECK_CERTIFICATES", "")
            ),
            enable_docs=_parse_bool(
                "ENABLE_DOCS", env.get("ENABLE_DOCS", "")
            ),
        )
