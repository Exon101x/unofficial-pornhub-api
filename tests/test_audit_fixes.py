"""Regression tests for the 2026-12-22 audit fixes (H1-H4, M1-M10, L1-L10).

All mocked: no live network, no real ffmpeg.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
import pytest

from pornhubdl.cache import ResolveCache
from pornhubdl.cli import _download, _download_progressive
from pornhubdl.config import Settings
from pornhubdl.extractor import (
    ExtractorError,
    InvalidQualityError,
    normalize_info,
    pick_format,
    public_info,
    safe_filename,
)
from pornhubdl.hls import build_ffmpeg_args
from pornhubdl.main import StreamLimiter
from pornhubdl.media import make_media_client, open_media_stream
from pornhubdl.ratelimit import RateLimiter
from pornhubdl.validation import InvalidUrlError, validate_media_url, validate_video_url
from tests.conftest import (
    HLS_BYTES,
    MEDIA_BYTES,
    PAGE_URL,
    FakeExtractor,
    FakeHlsStreamer,
    FakeMediaFetcher,
    FakeResponse,
    make_client,
)
from tests.test_hls_fallback import HlsExtractor, _fmt


# -- H1: UI escaping / key storage -------------------------------------------

def test_ui_has_no_innerhtml_or_localstorage() -> None:
    res = make_client().get("/")
    assert res.status_code == 200
    assert "innerHTML" not in res.text
    assert "localStorage" not in res.text
    assert "sessionStorage" in res.text
    assert "textContent" in res.text
    assert "content-security-policy" in res.headers
    assert res.headers["x-content-type-options"] == "nosniff"


# -- H2: redirect re-validation, media URL hardening -------------------------

def _mock_client(handler) -> httpx.AsyncClient:
    return make_media_client(
        5, transport=httpx.MockTransport(handler)
    )


def test_redirect_to_non_cdn_host_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302, headers={"Location": "https://169.254.169.254/latest/meta-data"}
        )

    async def attempt() -> None:
        async with _mock_client(handler) as client:
            async with open_media_stream(
                client, "https://ev.phncdn.com/v.mp4", {}
            ):
                pass

    with pytest.raises(InvalidUrlError):
        asyncio.run(attempt())


def test_redirect_within_cdn_followed_and_cookie_dropped_cross_host() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "ev.phncdn.com":
            return httpx.Response(
                302, headers={"Location": "https://cdn2.phncdn.com/v.mp4"}
            )
        return httpx.Response(200, content=b"video-bytes")

    async def fetch() -> bytes:
        async with _mock_client(handler) as client:
            async with open_media_stream(
                client,
                "https://ev.phncdn.com/v.mp4",
                {"Cookie": "session=secret", "Referer": "https://www.pornhub.com/"},
            ) as response:
                return await response.aread()

    assert asyncio.run(fetch()) == b"video-bytes"
    assert seen[0].headers["cookie"] == "session=secret"
    assert "cookie" not in seen[1].headers  # cross-host: dropped
    assert seen[1].headers["referer"] == "https://www.pornhub.com/"


def test_media_url_rejects_userinfo_and_nonstandard_port() -> None:
    for bad in (
        "https://user:pass@ev.phncdn.com/v.mp4",
        "https://ev.phncdn.com:8443/v.mp4",
        "https://ev.phncdn.com:notaport/v.mp4",
    ):
        with pytest.raises(InvalidUrlError):
            validate_media_url(bad)


def test_media_url_accepts_apex_and_trailing_dot() -> None:
    assert validate_media_url("https://phncdn.com/v.mp4")
    assert validate_media_url("https://ev.phncdn.com./v.mp4")
    assert validate_media_url("https://ev.phncdn.com:443/v.mp4")
    assert validate_video_url(
        "https://www.pornhub.com./view_video.php?viewkey=ph123abc456"
    )


# -- H3: stream concurrency + caps --------------------------------------------

def test_stream_limiter_global_and_per_identity() -> None:
    limiter = StreamLimiter(max_global=2, max_per_identity=1)
    first = limiter.try_acquire("a")
    assert first is not None
    assert limiter.try_acquire("a") is None  # per-identity cap
    second = limiter.try_acquire("b")
    assert second is not None
    assert limiter.try_acquire("c") is None  # global cap
    first()
    first()  # idempotent
    assert limiter.try_acquire("c") is not None


def test_stream_concurrency_cap_returns_429() -> None:
    client = make_client(
        max_concurrent_streams=1, max_concurrent_streams_per_identity=1
    )
    # Occupy the only slot as the test client identity would.
    app = client.app
    release = app.state.stream_limiter.try_acquire("testclient")
    assert release is not None
    try:
        res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
        assert res.status_code == 429
        assert res.json()["error"]["code"] == "too_many_streams"
    finally:
        release()
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 200


def test_stream_byte_cap_cuts_off() -> None:
    client = make_client(max_stream_bytes=100)
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 200
    assert res.content == MEDIA_BYTES[:100]


# -- H4: bounded cache, dedup, negative cache ---------------------------------

def test_cache_bounded_and_negative() -> None:
    async def run() -> None:
        cache = ResolveCache(ttl_seconds=60, max_entries=2,
                             negative_ttl_seconds=60)
        calls = 0

        async def factory() -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return {"formats": [1]}

        for i in range(4):
            await cache.get_or_resolve(f"url{i}", factory)
        assert len(cache) == 2  # LRU-bounded
        await cache.get_or_resolve("url3", factory)
        assert calls == 4  # served from cache

        failures = 0

        async def failing() -> dict[str, Any]:
            nonlocal failures
            failures += 1
            raise ExtractorError("extractor failed")

        for _ in range(3):
            with pytest.raises(ExtractorError):
                await cache.get_or_resolve("bad", failing)
        assert failures == 1  # negative cache

    asyncio.run(run())


def test_cache_dedups_concurrent_resolves() -> None:
    async def run() -> None:
        cache = ResolveCache(ttl_seconds=60, max_entries=8,
                             negative_ttl_seconds=60)
        calls = 0

        async def factory() -> dict[str, Any]:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return {"formats": [1]}

        results = await asyncio.gather(
            *(cache.get_or_resolve("same", factory) for _ in range(5))
        )
        assert calls == 1
        assert all(r == {"formats": [1]} for r in results)

    asyncio.run(run())


# -- M1: failed-auth throttling, query key scope ------------------------------

def test_failed_auth_throttled() -> None:
    client = make_client(
        api_keys=("secret-key",), auth_failure_limit_per_minute=3
    )
    for _ in range(3):
        res = client.get(
            "/api/resolve", params={"url": PAGE_URL},
            headers={"X-API-Key": "wrong"},
        )
        assert res.status_code == 401
    res = client.get(
        "/api/resolve", params={"url": PAGE_URL},
        headers={"X-API-Key": "wrong"},
    )
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "rate_limited"


def test_query_api_key_only_for_stream() -> None:
    client = make_client(api_keys=("secret-key",))
    res = client.get(
        "/api/resolve", params={"url": PAGE_URL, "api_key": "secret-key"}
    )
    assert res.status_code == 401  # header required here
    res = client.get(
        "/api/stream",
        params={"url": PAGE_URL, "quality": "720", "api_key": "secret-key"},
    )
    assert res.status_code == 200


# -- M2/M6/H2: ffmpeg argv -----------------------------------------------------

def test_ffmpeg_args_protocol_whitelist_and_crlf_stripped() -> None:
    args = build_ffmpeg_args(
        "https://hv-h.phncdn.com/v.m3u8",
        {
            "Referer": "https://www.pornhub.com/\r\nCookie: injected=1",
            "Origin": "https://www.pornhub.com",
            "User-Agent": "agent\r\nX-Evil: 1",
        },
        "pipe:1",
    )
    joined = " ".join(args)
    assert "-protocol_whitelist https,tls,tcp,crypto" in joined
    headers_arg = args[args.index("-headers") + 1]
    # Exactly the two forwarded headers, no injected third line.
    assert headers_arg.count("\r\n") == 2
    assert "\r\nCookie:" not in headers_arg
    ua_arg = args[args.index("-user_agent") + 1]
    assert "\r" not in ua_arg and "\n" not in ua_arg


# -- M3: quality/ext sanitization ----------------------------------------------

def test_safe_filename_sanitizes_quality_and_ext() -> None:
    name = safe_filename(
        "My Video", '720p";\r\nX-Evil: 1', "mp4/../../etc/passwd"
    )
    assert "\r" not in name and "\n" not in name and '"' not in name
    assert "/" not in name
    assert name.endswith(".mp4etcpasswd") or name.count(".") == 1


def test_normalize_info_sanitizes_and_coerces() -> None:
    info = normalize_info(
        {
            "title": "T",
            "duration": "612",  # wrong type -> None, not a crash
            "formats": [
                {
                    "format_id": "x",
                    "format_note": '720p";\r\nX-Evil: 1',
                    "height": "720",
                    "ext": "mp4/../../etc",
                    "protocol": "https",
                    "vcodec": "avc1",
                    "tbr": "fast",
                    "url": "https://ev.phncdn.com/v.mp4",
                }
            ],
        },
        PAGE_URL,
    )
    fmt = info["formats"][0]
    assert info["duration"] is None
    assert fmt["height"] is None and fmt["tbr"] is None
    assert "\r" not in fmt["quality"] and '"' not in fmt["quality"]
    assert "/" not in (fmt["ext"] or "")


# -- M4: generic error messages -------------------------------------------------

def test_extractor_error_does_not_leak_signed_url() -> None:
    class Leaky:
        async def extract(self, url: str) -> dict[str, Any]:
            raise ExtractorError(
                "failed https://ev.phncdn.com/v.mp4?hash=supersecret"
            )

    # Even if an extractor raises with detail, the API response is generic.
    client = make_client(extractor=Leaky())
    res = client.get("/api/resolve", params={"url": PAGE_URL})
    assert res.status_code == 502
    assert "supersecret" not in res.text
    assert res.json()["error"]["message"] == "extractor failed"


def test_unexpected_extractor_exception_is_structured_502() -> None:
    class Boom:
        async def extract(self, url: str) -> dict[str, Any]:
            raise RuntimeError("internal detail with ?hash=supersecret")

    client = make_client(extractor=Boom())
    res = client.get("/api/resolve", params={"url": PAGE_URL})
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "extractor_failed"
    assert "supersecret" not in res.text


# -- M5: header allowlist --------------------------------------------------------

def test_public_info_header_allowlist() -> None:
    info = {
        "formats": [
            {
                "format_id": "720",
                "http_headers": {
                    "User-Agent": "agent",
                    "Referer": "https://www.pornhub.com/",
                    "Cookie": "session=secret",
                    "Authorization": "Bearer secret",
                    "X-Api-Token": "secret",
                },
            }
        ]
    }
    headers = public_info(info)["formats"][0]["http_headers"]
    assert headers == {
        "User-Agent": "agent",
        "Referer": "https://www.pornhub.com/",
    }


# -- M8/L1: dotenv + config validation -------------------------------------------

def test_dotenv_loaded_and_env_wins(tmp_path, monkeypatch) -> None:
    (tmp_path / ".env").write_text(
        "API_KEY=from-dotenv\nRATE_LIMIT_PER_MINUTE=7\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    settings = Settings.from_env()
    assert settings.api_keys == ("from-dotenv",)
    assert settings.rate_limit_per_minute == 7
    monkeypatch.setenv("API_KEY", "from-env")
    assert Settings.from_env().api_keys == ("from-env",)


def test_config_validation() -> None:
    with pytest.raises(ValueError, match="PORT"):
        Settings(port=70000)
    with pytest.raises(ValueError, match="RATE_LIMIT"):
        Settings(rate_limit_per_minute=0)
    with pytest.raises(ValueError, match="EXTRACT_TIMEOUT"):
        Settings(extract_timeout_seconds=-1)
    with pytest.raises(ValueError, match="MAX_CONCURRENT_STREAMS"):
        Settings(max_concurrent_streams=0)


def test_config_bad_env_value_names_variable(monkeypatch) -> None:
    monkeypatch.setenv("PORT", "not-a-port")
    with pytest.raises(ValueError, match="PORT must be an integer"):
        Settings.from_env(load_env_file=False)
    monkeypatch.setenv("NO_CHECK_CERTIFICATES", "maybe")
    monkeypatch.delenv("PORT")
    with pytest.raises(ValueError, match="NO_CHECK_CERTIFICATES"):
        Settings.from_env(load_env_file=False)


# -- M9: Range 416 passthrough, HEAD ----------------------------------------------

class RangeNotSatisfiableFetcher(FakeMediaFetcher):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def open(self, url: str, headers: dict[str, str]):
        self.requests.append((url, dict(headers)))
        yield FakeResponse(
            416,
            {"content-range": f"bytes */{len(MEDIA_BYTES)}"},
            b"",
        )


def test_stream_416_passthrough_no_hls_fallback() -> None:
    streamer = FakeHlsStreamer()
    client = make_client(
        extractor=HlsExtractor(),
        media_fetcher=RangeNotSatisfiableFetcher(),
        hls_streamer=streamer,
    )
    res = client.get(
        "/api/stream",
        params={"url": PAGE_URL, "quality": "720"},
        headers={"Range": "bytes=999999-"},
    )
    assert res.status_code == 416
    assert res.json()["error"]["code"] == "range_not_satisfiable"
    assert res.headers["content-range"] == f"bytes */{len(MEDIA_BYTES)}"
    assert streamer.open_calls == []  # no fallback for 416


def test_stream_head_is_cheap() -> None:
    fetcher = FakeMediaFetcher()
    client = make_client(media_fetcher=fetcher)
    res = client.head("/api/stream", params={"url": PAGE_URL})
    assert res.status_code == 200
    assert fetcher.requests == []


def test_stream_401_no_hls_fallback() -> None:
    class UnauthorizedFetcher(FakeMediaFetcher):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def open(self, url: str, headers: dict[str, str]):
            self.requests.append((url, dict(headers)))
            yield FakeResponse(401, {}, b"no")

    streamer = FakeHlsStreamer()
    client = make_client(
        extractor=HlsExtractor(),
        media_fetcher=UnauthorizedFetcher(),
        hls_streamer=streamer,
    )
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 502
    assert streamer.open_calls == []


# -- M10: CLI .part atomic download + redirects ------------------------------------

def test_cli_download_part_rename_and_cleanup(tmp_path) -> None:
    out = tmp_path / "video.mp4"
    out.write_bytes(b"previous-complete-file")

    async def ok(url, headers, path, settings) -> int:
        assert path.name == "video.mp4.part"  # writes go to .part
        path.write_bytes(MEDIA_BYTES)
        return 200

    path = asyncio.run(
        _download(
            PAGE_URL, "720", str(out),
            extractor=FakeExtractor(), hls_streamer=FakeHlsStreamer(),
            progressive_downloader=ok, settings=Settings(),
        )
    )
    assert path == out
    assert out.read_bytes() == MEDIA_BYTES
    assert not (tmp_path / "video.mp4.part").exists()


def test_cli_download_failure_keeps_existing_file(tmp_path) -> None:
    out = tmp_path / "video.mp4"
    out.write_bytes(b"previous-complete-file")

    async def dies_midway(url, headers, path, settings) -> int:
        path.write_bytes(b"partial")
        raise httpx.ConnectError("boom")

    with pytest.raises(ExtractorError, match="media fetch failed"):
        asyncio.run(
            _download(
                PAGE_URL, "720", str(out),
                extractor=FakeExtractor(), hls_streamer=FakeHlsStreamer(),
                progressive_downloader=dies_midway, settings=Settings(),
            )
        )
    assert out.read_bytes() == b"previous-complete-file"
    assert not (tmp_path / "video.mp4.part").exists()


def test_cli_progressive_follows_validated_redirect(tmp_path) -> None:
    # _download_progressive against a mock transport via media client
    # is covered by open_media_stream tests; here assert the CLI uses
    # the shared redirect-validating path (no follow_redirects=True
    # anywhere in cli/media modules).
    import pornhubdl.cli as cli
    import pornhubdl.media as media
    import inspect

    assert "open_media_stream" in inspect.getsource(cli._download_progressive)
    assert "follow_redirects=False" in inspect.getsource(media.make_media_client)


# -- L2: rate limiter pruning -------------------------------------------------------

def test_rate_limiter_prunes_expired_identities() -> None:
    limiter = RateLimiter(5)
    for i in range(1100):
        limiter.allow(f"ip-{i}")
    # Backdate everything, then one more call triggers the sweep.
    for window in limiter._hits.values():
        window[0] -= 3600
    limiter.allow("fresh")
    assert len(limiter._hits) == 1


# -- L4: pick_format ------------------------------------------------------------------

def test_pick_format_unknown_quality_raises() -> None:
    formats = [_fmt("720", 720, "https", "mp4")]
    with pytest.raises(InvalidQualityError):
        pick_format(formats, quality="banana")
    with pytest.raises(InvalidQualityError):
        pick_format(formats, quality="720pp")
    assert pick_format(formats, quality="720p")["format_id"] == "720"
    # Below-minimum numeric quality returns the lowest available.
    assert pick_format(formats, quality="144")["format_id"] == "720"


def test_stream_unknown_quality_is_400() -> None:
    client = make_client()
    res = client.get(
        "/api/stream", params={"url": PAGE_URL, "quality": "banana"}
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_quality"


# -- L7: docs gating, health ------------------------------------------------------------

def test_docs_disabled_by_default_and_health_minimal() -> None:
    client = make_client()
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert "auth" not in health


def test_docs_enabled_with_setting() -> None:
    client = make_client(enable_docs=True)
    assert client.get("/openapi.json").status_code == 200
