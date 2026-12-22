"""Unofficial PornHub downloader API.

Self-hosted FastAPI service that resolves a PornHub video page URL to
metadata and direct stream/download links (via yt-dlp), and can pipe
the media bytes back with Range support for seeking and resumable
downloads. When the CDN rejects the (IP-bound) progressive URL, the
stream endpoint falls back to remuxing the matching HLS playlist
through ffmpeg; see app/hls.py.

Adults only. Only download content you have the rights to, and respect
the site's terms and your local law.
"""
from __future__ import annotations

import hmac
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from .config import Settings
from .extractor import (
    Extractor,
    ExtractorError,
    VideoNotFoundError,
    YtDlpExtractor,
    find_hls_fallback,
    is_hls_format,
    media_headers,
    pick_format,
    public_info,
)
from .hls import FfmpegHlsStreamer, HlsStreamError
from .ratelimit import RateLimiter
from .validation import InvalidUrlError, validate_media_url, validate_video_url

VERSION = "0.1.0"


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
    """Fetch media bytes from the CDN. Injectable for tests."""

    def __init__(
        self, timeout_seconds: float = 30.0, no_check_certificates: bool = False
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.no_check_certificates = no_check_certificates

    @asynccontextmanager
    async def open(
        self, url: str, headers: dict[str, str]
    ) -> AsyncIterator[httpx.Response]:
        timeout = httpx.Timeout(self.timeout_seconds, read=None)
        # trust_env=False: some environments export NO_PROXY patterns
        # httpx cannot parse. Pass the https proxy explicitly instead.
        proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            trust_env=False,
            proxy=proxy or None,
            verify=not self.no_check_certificates,
        ) as client:
            async with client.stream("GET", url, headers=headers) as response:
                yield response


def _safe_filename(title: str, quality: str, ext: str | None) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", title).strip("._")[:80] or "video"
    return f"{stem}_{quality}.{ext or 'mp4'}"


def create_app(
    settings: Settings | None = None,
    extractor: Extractor | None = None,
    media_fetcher: Any | None = None,
    hls_streamer: Any | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="Unofficial PornHub Downloader API",
        version=VERSION,
        description=(
            "Resolve PornHub video pages to stream/download links and "
            "pipe the bytes with Range support. Adults only."
        ),
    )
    app.state.settings = settings
    app.state.extractor = extractor or YtDlpExtractor(
        settings.extract_timeout_seconds, settings.no_check_certificates
    )
    app.state.media_fetcher = media_fetcher or HttpxMediaFetcher(
        settings.upstream_timeout_seconds, settings.no_check_certificates
    )
    app.state.hls_streamer = hls_streamer or FfmpegHlsStreamer(
        no_check_certificates=settings.no_check_certificates,
        first_chunk_timeout_seconds=settings.upstream_timeout_seconds,
    )
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.cache: dict[str, tuple[float, dict[str, Any]]] = {}

    # -- auth + rate limit -------------------------------------------------
    def guard(request: Request) -> JSONResponse | None:
        identity = request.client.host if request.client else "unknown"
        if settings.api_keys:
            supplied = request.headers.get("x-api-key") or request.query_params.get(
                "api_key", ""
            )
            matched = None
            for key in settings.api_keys:
                if supplied and hmac.compare_digest(supplied, key):
                    matched = key
            if matched is None:
                return error_response(
                    401, "unauthorized", "a valid X-API-Key header is required"
                )
            identity = f"key:{matched[:8]}"
        allowed, retry_after = app.state.rate_limiter.allow(identity)
        if not allowed:
            return error_response(
                429,
                "rate_limited",
                "too many requests, slow down",
                retry_after=retry_after,
            )
        return None

    async def resolve(url: str) -> dict[str, Any]:
        now = time.monotonic()
        cached = app.state.cache.get(url)
        if cached and cached[0] > now:
            return cached[1]
        info = await app.state.extractor.extract(url)
        if settings.cache_ttl_seconds > 0:
            app.state.cache[url] = (now + settings.cache_ttl_seconds, info)
        return info

    async def resolve_or_error(url: str) -> dict[str, Any] | JSONResponse:
        try:
            normalized = validate_video_url(url)
        except InvalidUrlError as exc:
            return error_response(400, "invalid_url", str(exc))
        try:
            info = await resolve(normalized)
        except VideoNotFoundError as exc:
            return error_response(404, "video_unavailable", str(exc))
        except ExtractorError as exc:
            return error_response(502, "extractor_failed", str(exc))
        if not info.get("formats"):
            return error_response(
                404, "video_unavailable", "no playable formats were found"
            )
        return info

    # -- routes ------------------------------------------------------------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": VERSION, "auth": bool(settings.api_keys)}

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return INDEX_HTML

    @app.get("/api/resolve")
    async def resolve_get(request: Request, url: str = Query(...)) -> Any:
        if (blocked := guard(request)) is not None:
            return blocked
        info = await resolve_or_error(url)
        return info if isinstance(info, JSONResponse) else public_info(info)

    @app.post("/api/resolve")
    async def resolve_post(request: Request, payload: ResolveRequest) -> Any:
        if (blocked := guard(request)) is not None:
            return blocked
        info = await resolve_or_error(payload.url)
        return info if isinstance(info, JSONResponse) else public_info(info)

    @app.get("/api/stream")
    async def stream(
        request: Request,
        url: str = Query(...),
        quality: str | None = Query(None),
        format_id: str | None = Query(None),
        download: int = Query(0),
    ) -> Any:
        if (blocked := guard(request)) is not None:
            return blocked
        info = await resolve_or_error(url)
        if isinstance(info, JSONResponse):
            return info
        fmt = pick_format(info["formats"], quality=quality, format_id=format_id)
        if fmt is None:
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
            except InvalidUrlError as exc:
                return error_response(502, "extractor_failed", str(exc))
            context = app.state.hls_streamer.open(
                playlist_url, media_headers(hls_fmt)
            )
            try:
                chunks = await context.__aenter__()
            except HlsStreamError as exc:
                return error_response(502, "upstream_failed", str(exc))

            async def hls_body() -> AsyncIterator[bytes]:
                try:
                    async for chunk in chunks:
                        yield chunk
                finally:
                    # Client disconnect closes this generator, which
                    # exits the context and kills ffmpeg.
                    await context.__aexit__(None, None, None)

            disposition = "attachment" if download else "inline"
            filename = _safe_filename(info["title"], hls_fmt["quality"], "mp4")
            return StreamingResponse(
                hls_body(),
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
        except InvalidUrlError as exc:
            return error_response(502, "extractor_failed", str(exc))

        upstream_headers = media_headers(fmt)
        if range_header := request.headers.get("range"):
            upstream_headers["Range"] = range_header

        fetcher = app.state.media_fetcher
        context = fetcher.open(media_url, upstream_headers)
        try:
            upstream = await context.__aenter__()
        except httpx.HTTPError as exc:
            if fallback := find_hls_fallback(info["formats"], fmt):
                return await hls_response(fallback)
            return error_response(502, "upstream_failed", f"media fetch failed: {exc}")
        if upstream.status_code not in (200, 206):
            status = upstream.status_code
            await context.__aexit__(None, None, None)
            # Progressive URLs are IP-bound; a 474 here usually means
            # this server's egress differs from the extractor's. The
            # HLS playlist at the same quality is not IP-bound.
            if fallback := find_hls_fallback(info["formats"], fmt):
                return await hls_response(fallback)
            return error_response(
                502,
                "upstream_failed",
                f"media host returned HTTP {status}",
            )

        async def body() -> AsyncIterator[bytes]:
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
        filename = _safe_filename(info["title"], fmt["quality"], fmt.get("ext"))
        headers["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        return StreamingResponse(
            body(), status_code=upstream.status_code, headers=headers
        )

    return app


app = create_app()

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
document.getElementById('key').value = localStorage.getItem('api_key') || '';
document.getElementById('go').onclick = async () => {
  const url = document.getElementById('url').value.trim();
  const key = document.getElementById('key').value.trim();
  localStorage.setItem('api_key', key);
  out.innerHTML = '<p>Resolving…</p>';
  const headers = key ? {'X-API-Key': key} : {};
  const res = await fetch('/api/resolve?url=' + encodeURIComponent(url), {headers});
  const data = await res.json();
  if (!res.ok) {
    out.innerHTML = '<p class="error">' + (data.error?.message || res.status) + '</p>';
    return;
  }
  const keyQs = key ? '&api_key=' + encodeURIComponent(key) : '';
  let html = '<h2>' + data.title + '</h2>';
  if (data.thumbnail) html += '<img src="' + data.thumbnail + '" style="max-width:100%">';
  for (const f of data.formats) {
    const stream = '/api/stream?url=' + encodeURIComponent(url) +
      '&format_id=' + encodeURIComponent(f.format_id) + keyQs;
    const size = f.filesize ? ' · ' + (f.filesize/1048576).toFixed(1) + ' MB' : '';
    html += '<div class="fmt"><strong>' + f.quality + '</strong><span>' +
      (f.ext || '') + (f.protocol ? ' · ' + f.protocol : '') + size + '</span>' +
      '<a href="' + stream + '">Stream</a>' +
      '<a href="' + stream + '&download=1">Download</a>' +
      '<a href="' + f.url + '" rel="noreferrer">Direct link</a></div>';
  }
  const progressive = data.formats.filter(f => (f.protocol || '').startsWith('http'));
  const best = progressive[progressive.length - 1] || data.formats[data.formats.length - 1];
  html += '<video controls src="/api/stream?url=' + encodeURIComponent(url) +
    '&format_id=' + encodeURIComponent(best.format_id) + keyQs + '"></video>';
  out.innerHTML = html;
};
</script>
</body>
</html>
"""
