"""Unofficial PornHub downloader API.

Self-hosted FastAPI service that resolves a PornHub video page URL to
metadata and direct stream/download links (via yt-dlp), and can pipe
the media bytes back with Range support for seeking and resumable
downloads. When the CDN rejects the (IP-bound) progressive URL, the
stream endpoint falls back to remuxing the matching HLS playlist
through ffmpeg; see pornhubdl/hls.py.

Adults only. Only download content you have the rights to, and respect
the site's terms and your local law.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import __version__
from .cache import ResolveCache
from .config import Settings
from .extractor import (
    Extractor,
    ExtractorError,
    InvalidQualityError,
    VideoNotFoundError,
    YtDlpExtractor,
    find_hls_fallback,
    is_hls_format,
    media_headers,
    pick_format,
    public_info,
    safe_filename,
)
from .hls import FfmpegHlsStreamer, HlsStreamError
from .media import make_media_client, open_media_stream
from .ratelimit import RateLimiter
from .validation import InvalidUrlError, validate_media_url, validate_video_url

logger = logging.getLogger(__name__)

VERSION = __version__


def error_response(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    body["error"].update(extra)
    headers = {}
    if "retry_after" in extra:
        headers["Retry-After"] = str(extra["retry_after"])
    return JSONResponse(body, status_code=status, headers=headers)


class ResolveRequest(BaseModel):
    url: str


class HttpxMediaFetcher:
    """Fetch media bytes from the CDN. Injectable for tests.

    Redirects are followed manually with per-hop re-validation
    (pornhubdl/media.py), never automatically.
    """

    def __init__(
        self, timeout_seconds: float = 30.0, no_check_certificates: bool = False
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.no_check_certificates = no_check_certificates

    @asynccontextmanager
    async def open(
        self, url: str, headers: dict[str, str]
    ) -> AsyncIterator[httpx.Response]:
        async with make_media_client(
            self.timeout_seconds, self.no_check_certificates
        ) as client:
            async with open_media_stream(client, url, headers) as response:
                yield response


class StreamLimiter:
    """Cap concurrent streams globally and per identity.

    Rate limiting alone doesn't bound resource use: each stream can
    hold a socket (and an ffmpeg process) for a long time. Excess
    streams are rejected immediately with 429 rather than queued.
    """

    def __init__(self, max_global: int, max_per_identity: int) -> None:
        self.max_global = max(1, max_global)
        self.max_per_identity = max(1, max_per_identity)
        self._active = 0
        self._per_identity: dict[str, int] = {}
        self._lock = threading.Lock()

    def try_acquire(self, identity: str) -> Callable[[], None] | None:
        with self._lock:
            if self._active >= self.max_global:
                return None
            if self._per_identity.get(identity, 0) >= self.max_per_identity:
                return None
            self._active += 1
            self._per_identity[identity] = (
                self._per_identity.get(identity, 0) + 1
            )

        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                self._active -= 1
                remaining = self._per_identity.get(identity, 1) - 1
                if remaining <= 0:
                    self._per_identity.pop(identity, None)
                else:
                    self._per_identity[identity] = remaining

        return release


class _RedactApiKeyFilter(logging.Filter):
    """Keep ?api_key=... values out of uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "api_key=" in message:
            record.msg = re.sub(
                r"(api_key=)[^&\s\"']+", r"\1<redacted>", message
            )
            record.args = ()
        return True


def _install_log_redaction() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(f, _RedactApiKeyFilter) for f in access_logger.filters
    ):
        access_logger.addFilter(_RedactApiKeyFilter())


def _is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def create_app(
    settings: Settings | None = None,
    extractor: Extractor | None = None,
    media_fetcher: Any | None = None,
    hls_streamer: Any | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    _install_log_redaction()
    if not settings.api_keys and not _is_loopback(settings.host):
        logger.warning(
            "API_KEY is not set and HOST=%s is not loopback: anyone who "
            "can reach this server can use it as a download proxy. Set "
            "API_KEY before exposing it beyond a trusted network.",
            settings.host,
        )
    app = FastAPI(
        title="Unofficial PornHub Downloader API",
        version=VERSION,
        description=(
            "Resolve PornHub video pages to stream/download links and "
            "pipe the bytes with Range support. Adults only."
        ),
        # Interactive docs are off unless ENABLE_DOCS=true; otherwise
        # they would be exposed unauthenticated next to the API.
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    app.state.settings = settings
    app.state.extractor = extractor or YtDlpExtractor(
        settings.extract_timeout_seconds,
        settings.no_check_certificates,
        max_concurrency=settings.extractor_max_concurrency,
    )
    app.state.media_fetcher = media_fetcher or HttpxMediaFetcher(
        settings.upstream_timeout_seconds, settings.no_check_certificates
    )
    app.state.hls_streamer = hls_streamer or FfmpegHlsStreamer(
        no_check_certificates=settings.no_check_certificates,
        first_chunk_timeout_seconds=settings.upstream_timeout_seconds,
        max_seconds=settings.max_stream_seconds,
    )
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.auth_failure_limiter = RateLimiter(
        settings.auth_failure_limit_per_minute
    )
    app.state.cache = ResolveCache(
        ttl_seconds=settings.cache_ttl_seconds,
        max_entries=settings.cache_max_entries,
        negative_ttl_seconds=settings.negative_cache_ttl_seconds,
    )
    app.state.stream_limiter = StreamLimiter(
        settings.max_concurrent_streams,
        settings.max_concurrent_streams_per_identity,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    # -- auth + rate limit -------------------------------------------------
    def guard(
        request: Request, *, allow_query_key: bool = False
    ) -> tuple[JSONResponse | None, str]:
        """Returns (error_response_or_None, rate-limit identity).

        The query-string key is accepted only where allow_query_key
        (the stream endpoint, for <video src>); everywhere else the
        header is required, so keys stay out of URLs and logs.
        Failed auth is throttled per IP before the normal limiter.
        """
        client_ip = request.client.host if request.client else "unknown"
        identity = client_ip
        if settings.api_keys:
            supplied = request.headers.get("x-api-key") or ""
            if not supplied and allow_query_key:
                supplied = request.query_params.get("api_key", "")
            matched = None
            for key in settings.api_keys:
                if supplied and hmac.compare_digest(supplied, key):
                    matched = key
            if matched is None:
                allowed, retry_after = (
                    app.state.auth_failure_limiter.allow(client_ip)
                )
                if not allowed:
                    return (
                        error_response(
                            429,
                            "rate_limited",
                            "too many failed authentication attempts",
                            retry_after=retry_after,
                        ),
                        identity,
                    )
                return (
                    error_response(
                        401,
                        "unauthorized",
                        "a valid X-API-Key header is required",
                    ),
                    identity,
                )
            identity = "key:" + hashlib.sha256(
                matched.encode()
            ).hexdigest()[:16]
        allowed, retry_after = app.state.rate_limiter.allow(identity)
        if not allowed:
            return (
                error_response(
                    429,
                    "rate_limited",
                    "too many requests, slow down",
                    retry_after=retry_after,
                ),
                identity,
            )
        return None, identity

    async def resolve(url: str) -> dict[str, Any]:
        return await app.state.cache.get_or_resolve(
            url, lambda: app.state.extractor.extract(url)
        )

    async def resolve_or_error(url: str) -> dict[str, Any] | JSONResponse:
        try:
            normalized = validate_video_url(url)
        except InvalidUrlError as exc:
            return error_response(400, "invalid_url", str(exc))
        try:
            info = await resolve(normalized)
        except VideoNotFoundError:
            return error_response(
                404,
                "video_unavailable",
                "video is private, removed, or unavailable",
            )
        except ExtractorError:
            return error_response(502, "extractor_failed", "extractor failed")
        except Exception:
            logger.exception("unexpected extractor error for %s", normalized)
            return error_response(502, "extractor_failed", "extractor failed")
        if not info.get("formats"):
            return error_response(
                404, "video_unavailable", "no playable formats were found"
            )
        return info

    def capped_body(
        chunks: AsyncIterator[bytes], release: Callable[[], None]
    ) -> AsyncIterator[bytes]:
        """Apply per-stream byte/duration caps; always release the slot."""

        async def body() -> AsyncIterator[bytes]:
            started = time.monotonic()
            sent = 0
            try:
                async for chunk in chunks:
                    if (
                        settings.max_stream_seconds > 0
                        and time.monotonic() - started
                        > settings.max_stream_seconds
                    ):
                        logger.info("stream cut off at duration cap")
                        break
                    if settings.max_stream_bytes > 0:
                        remaining = settings.max_stream_bytes - sent
                        if remaining <= 0:
                            logger.info("stream cut off at byte cap")
                            break
                        chunk = chunk[:remaining]
                    sent += len(chunk)
                    yield chunk
            finally:
                release()

        return body()

    # -- routes ------------------------------------------------------------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": VERSION}

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(
            INDEX_HTML,
            headers={
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'unsafe-inline'; "
                    "style-src 'unsafe-inline'; img-src https: data:; "
                    "media-src 'self'; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors 'none'"
                )
            },
        )

    @app.get("/api/resolve")
    async def resolve_get(request: Request, url: str = Query(...)) -> Any:
        blocked, _ = guard(request)
        if blocked is not None:
            return blocked
        info = await resolve_or_error(url)
        return info if isinstance(info, JSONResponse) else public_info(info)

    @app.post("/api/resolve")
    async def resolve_post(request: Request, payload: ResolveRequest) -> Any:
        blocked, _ = guard(request)
        if blocked is not None:
            return blocked
        info = await resolve_or_error(payload.url)
        return info if isinstance(info, JSONResponse) else public_info(info)

    @app.head("/api/stream")
    async def stream_head(request: Request) -> Any:
        # Cheap HEAD: auth + rate limit only, no resolve/fetch/ffmpeg.
        blocked, _ = guard(request, allow_query_key=True)
        if blocked is not None:
            return blocked
        return Response(
            status_code=200,
            headers={"Accept-Ranges": "bytes", "Content-Type": "video/mp4"},
        )

    @app.get("/api/stream")
    async def stream(
        request: Request,
        url: str = Query(...),
        quality: str | None = Query(None),
        format_id: str | None = Query(None),
        download: int = Query(0),
    ) -> Any:
        blocked, identity = guard(request, allow_query_key=True)
        if blocked is not None:
            return blocked
        release = app.state.stream_limiter.try_acquire(identity)
        if release is None:
            return error_response(
                429,
                "too_many_streams",
                "too many concurrent streams, try again shortly",
                retry_after=5,
            )
        try:
            return await _stream(request, url, quality, format_id, download, release)
        except BaseException:
            release()
            raise

    async def _stream(
        request: Request,
        url: str,
        quality: str | None,
        format_id: str | None,
        download: int,
        release: Callable[[], None],
    ) -> Any:
        """Stream body; owns ``release`` once it returns a response.

        Every non-streaming return path releases the slot itself; a
        StreamingResponse transfers ownership to capped_body.
        """
        info = await resolve_or_error(url)
        if isinstance(info, JSONResponse):
            release()
            return info
        try:
            fmt = pick_format(info["formats"], quality=quality, format_id=format_id)
        except InvalidQualityError as exc:
            release()
            return error_response(400, "invalid_quality", str(exc))
        if fmt is None:
            release()
            return error_response(
                404, "format_not_found", "requested quality/format is not available"
            )

        async def hls_response(hls_fmt: dict[str, Any]) -> Any:
            """Pipe an HLS playlist through ffmpeg as fragmented MP4.

            Range is ignored on this path (always 200, no
            Content-Length): ffmpeg remuxes from the start, so there
            is no byte offset to seek to. Seeking/resume need the
            progressive path.
            """
            try:
                playlist_url = validate_media_url(hls_fmt["url"])
            except InvalidUrlError:
                release()
                return error_response(
                    502, "extractor_failed", "extractor returned an invalid media URL"
                )
            context = app.state.hls_streamer.open(
                playlist_url, media_headers(hls_fmt)
            )
            try:
                chunks = await context.__aenter__()
            except HlsStreamError as exc:
                release()
                # Messages are generic by construction (see pornhubdl/hls.py).
                return error_response(502, "upstream_failed", str(exc))
            except Exception:
                release()
                logger.exception("unexpected HLS streamer error")
                return error_response(502, "upstream_failed", "HLS stream failed")

            async def hls_chunks() -> AsyncIterator[bytes]:
                try:
                    async for chunk in chunks:
                        yield chunk
                finally:
                    # Client disconnect closes this generator, which
                    # exits the context and kills ffmpeg.
                    await context.__aexit__(None, None, None)

            disposition = "attachment" if download else "inline"
            filename = safe_filename(info["title"], hls_fmt["quality"], "mp4")
            return StreamingResponse(
                capped_body(hls_chunks(), release),
                status_code=200,
                headers={
                    "Content-Type": "video/mp4",
                    "Accept-Ranges": "none",
                    "Content-Disposition": (
                        f'{disposition}; filename="{filename}"'
                    ),
                },
            )

        # An explicitly requested HLS format goes straight to ffmpeg;
        # there are no progressive bytes to pipe for a playlist.
        if is_hls_format(fmt):
            return await hls_response(fmt)

        try:
            media_url = validate_media_url(fmt["url"])
        except InvalidUrlError:
            release()
            return error_response(
                502, "extractor_failed", "extractor returned an invalid media URL"
            )

        upstream_headers = media_headers(fmt)
        if range_header := request.headers.get("range"):
            upstream_headers["Range"] = range_header
        if if_range := request.headers.get("if-range"):
            upstream_headers["If-Range"] = if_range

        fetcher = app.state.media_fetcher
        context = fetcher.open(media_url, upstream_headers)
        try:
            upstream = await context.__aenter__()
        except (httpx.HTTPError, InvalidUrlError) as exc:
            # Includes redirect hops that fail re-validation.
            logger.warning("media fetch failed: %s", exc)
            if fallback := find_hls_fallback(info["formats"], fmt):
                return await hls_response(fallback)
            release()
            return error_response(502, "upstream_failed", "media fetch failed")
        if upstream.status_code == 416:
            # Unsatisfiable range: pass it through, don't fall back to
            # a full 200 the client didn't ask for.
            content_range = upstream.headers.get("content-range")
            await context.__aexit__(None, None, None)
            release()
            response = error_response(
                416, "range_not_satisfiable", "requested range is not satisfiable"
            )
            if content_range:
                response.headers["Content-Range"] = content_range
            return response
        if upstream.status_code not in (200, 206):
            status = upstream.status_code
            await context.__aexit__(None, None, None)
            # Progressive URLs are IP-bound; a 474 (or 5xx) here
            # usually means this server's egress differs from the
            # extractor's. The HLS playlist at the same quality is
            # not IP-bound. Client errors like 401/403 are not
            # fallback triggers.
            if status == 474 or status >= 500:
                if fallback := find_hls_fallback(info["formats"], fmt):
                    return await hls_response(fallback)
            release()
            return error_response(
                502,
                "upstream_failed",
                f"media host returned HTTP {status}",
            )

        async def progressive_chunks() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_bytes(64 * 1024):
                    yield chunk
            finally:
                await context.__aexit__(None, None, None)

        headers = {"Accept-Ranges": "bytes"}
        for name in ("content-type", "content-length", "content-range"):
            if upstream.headers.get(name):
                headers[name.title()] = upstream.headers[name]
        disposition = "attachment" if download else "inline"
        filename = safe_filename(info["title"], fmt["quality"], fmt.get("ext"))
        headers["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        return StreamingResponse(
            capped_body(progressive_chunks(), release),
            status_code=upstream.status_code,
            headers=headers,
        )

    return app


app = create_app()

# The UI builds DOM nodes with textContent/createElement only: titles
# and other metadata are uploader-controlled, so interpolating them
# into innerHTML would be stored XSS. The API key lives in
# sessionStorage (cleared with the tab), never localStorage.
INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Unofficial PornHub Downloader API</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 760px; margin: 2rem auto;
         padding: 0 1rem; background: #111; color: #eee; }
  h1 { font-size: 1.4rem; } .accent { color: #f90; }
  input[type=url], input[type=password] { width: 100%; padding: .6rem; margin: .3rem 0;
         border-radius: 6px; border: 1px solid #444; background: #1c1c1c; color: #eee; }
  button { background: #f90; color: #111; border: 0; padding: .6rem 1.2rem;
           border-radius: 6px; font-weight: 600; cursor: pointer; }
  .fmt { display: flex; gap: 1rem; align-items: center; padding: .5rem 0;
         border-bottom: 1px solid #333; }
  .fmt a { color: #f90; } video { width: 100%; margin-top: 1rem; background: #000; }
  .error { color: #f66; } small { color: #999; }
</style>
</head>
<body>
<h1>Unofficial <span class="accent">PornHub</span> Downloader API</h1>
<p><small>Adults only. Only download content you have the rights to.
Respect the site's terms and your local law.</small></p>
<input type="url" id="url" placeholder="https://www.pornhub.com/view_video.php?viewkey=...">
<input type="password" id="key" placeholder="API key (only if the server requires one)">
<button id="go">Resolve</button>
<div id="out"></div>
<script>
const out = document.getElementById('out');
const el = (tag, text) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
};
const httpsUrl = (value) => {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' ? parsed.href : null;
  } catch { return null; }
};
document.getElementById('key').value = sessionStorage.getItem('api_key') || '';
document.getElementById('go').onclick = async () => {
  const url = document.getElementById('url').value.trim();
  const key = document.getElementById('key').value.trim();
  sessionStorage.setItem('api_key', key);
  out.replaceChildren(el('p', 'Resolving…'));
  const headers = key ? {'X-API-Key': key} : {};
  let data, ok;
  try {
    const res = await fetch('/api/resolve?url=' + encodeURIComponent(url), {headers});
    data = await res.json();
    ok = res.ok;
    if (!ok) throw new Error(data.error?.message || res.status);
  } catch (err) {
    const p = el('p', String(err.message || err));
    p.className = 'error';
    out.replaceChildren(p);
    return;
  }
  const keyQs = key ? '&api_key=' + encodeURIComponent(key) : '';
  const nodes = [el('h2', data.title || 'Untitled')];
  const thumb = data.thumbnail && httpsUrl(data.thumbnail);
  if (thumb) {
    const img = el('img');
    img.src = thumb;
    img.style.maxWidth = '100%';
    img.alt = '';
    nodes.push(img);
  }
  for (const f of data.formats) {
    const stream = '/api/stream?url=' + encodeURIComponent(url) +
      '&format_id=' + encodeURIComponent(f.format_id) + keyQs;
    const size = f.filesize ? ' · ' + (f.filesize/1048576).toFixed(1) + ' MB' : '';
    const row = el('div');
    row.className = 'fmt';
    row.append(el('strong', f.quality || ''),
               el('span', (f.ext || '') + (f.protocol ? ' · ' + f.protocol : '') + size));
    const streamLink = el('a', 'Stream'); streamLink.href = stream;
    const downloadLink = el('a', 'Download'); downloadLink.href = stream + '&download=1';
    row.append(streamLink, downloadLink);
    const direct = f.url && httpsUrl(f.url);
    if (direct) {
      const directLink = el('a', 'Direct link');
      directLink.href = direct;
      directLink.rel = 'noreferrer';
      row.append(directLink);
    }
    nodes.push(row);
  }
  const progressive = data.formats.filter(f => (f.protocol || '').startsWith('http'));
  const best = progressive[progressive.length - 1] || data.formats[data.formats.length - 1];
  if (best) {
    const video = el('video');
    video.controls = true;
    video.src = '/api/stream?url=' + encodeURIComponent(url) +
      '&format_id=' + encodeURIComponent(best.format_id) + keyQs;
    nodes.push(video);
  }
  out.replaceChildren(...nodes);
};
</script>
</body>
</html>
"""
