"""yt-dlp backed extractor.

The extractor is a small object with one method, ``extract(url) -> dict``,
so tests can substitute a fake and never touch the network.

Everything yt-dlp returns is treated as untrusted (titles and format
metadata are uploader-controlled): numeric fields are coerced,
quality/ext are allowlist-sanitized before they can reach a
``Content-Disposition`` header or a filesystem path, header values
have CR/LF stripped, and exception text — which can contain signed
URLs — is logged server-side, never returned to clients.
"""
from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class VideoNotFoundError(Exception):
    """The video is private, removed, or otherwise unavailable (404)."""


class ExtractorError(Exception):
    """The extractor failed for an upstream reason (502)."""


class InvalidQualityError(ValueError):
    """The requested quality string cannot be understood (400)."""


# Word-boundary patterns: plain substrings misfire ("age" matches
# "message", "removed" matches unrelated errors).
_NOT_FOUND_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bprivate video\b",
        r"\bvideo (?:is )?unavailable\b",
        r"\bthis video is unavailable\b",
        r"\bvideo (?:has been |was )?removed\b",
        r"\bnot found\b",
        r"\bhttp error 404\b",
        r"\bmembers only\b",
        r"\blogin required\b",
        r"\bsign in\b",
        r"\bage[- ]restricted\b",
        r"\bage verification\b",
        r"\bverify your age\b",
    )
)

_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SAFE_EXT_RE = re.compile(r"[^a-z0-9]+")
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

# Headers safe to return to API clients. Anything else yt-dlp attaches
# (Cookie, Authorization, tokens) stays server-side.
_PUBLIC_HEADERS = {
    "user-agent",
    "referer",
    "origin",
    "accept",
    "accept-language",
    "sec-fetch-mode",
}


def _coerce_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _coerce_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _sanitize_quality(value: Any) -> str:
    cleaned = _SAFE_TOKEN_RE.sub("_", str(value)).strip("_-")[:32]
    return cleaned or "unknown"


def _sanitize_ext(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = _SAFE_EXT_RE.sub("", value.lower())[:10]
    return cleaned or None


def safe_filename(title: str, quality: str, ext: str | None) -> str:
    """Download filename with every component allowlist-sanitized."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(title)).strip("._")[:80]
    return (
        f"{stem or 'video'}_{_sanitize_quality(quality)}"
        f".{_sanitize_ext(ext) or 'mp4'}"
    )


def _quality_label(fmt: dict[str, Any]) -> str:
    height = _coerce_number(fmt.get("height"))
    if height:
        return f"{int(height)}p"
    return _sanitize_quality(
        fmt.get("format_note") or fmt.get("format_id") or "unknown"
    )


def _clean_header_value(value: Any) -> str:
    # CR/LF in a header value is header injection (notably into
    # ffmpeg's -headers argument); strip all control characters.
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()


def _http_headers(fmt: dict[str, Any], info: dict[str, Any]) -> dict[str, str]:
    """Headers yt-dlp says the CDN expects for this format.

    Kept whole internally (the streamer sends them upstream, Cookie
    included); ``public_info`` allowlists before anything is returned
    to API clients.
    """
    headers = fmt.get("http_headers") or info.get("http_headers") or {}
    if not isinstance(headers, dict):
        return {}
    return {
        str(k): _clean_header_value(v)
        for k, v in headers.items()
        if v is not None and _HEADER_NAME_RE.match(str(k))
    }


def public_info(info: dict[str, Any]) -> dict[str, Any]:
    """Copy of a resolved info dict safe to return to clients.

    Only allowlisted http_headers survive: Cookie/Authorization/token
    headers are CDN credentials, not something API clients need.
    Referer/User-Agent stay, since direct-link users may need them.
    """
    formats = []
    for fmt in info.get("formats") or []:
        fmt = dict(fmt)
        headers = fmt.get("http_headers")
        if headers:
            fmt["http_headers"] = {
                k: v
                for k, v in headers.items()
                if k.lower() in _PUBLIC_HEADERS
            }
        formats.append(fmt)
    return {**info, "formats": formats}


DEFAULT_MEDIA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; unofficial-pornhub-api)",
    "Referer": "https://www.pornhub.com/",
    "Origin": "https://www.pornhub.com",
}


def media_headers(fmt: dict[str, Any]) -> dict[str, str]:
    """Upstream headers for a format: defaults under yt-dlp's headers.

    yt-dlp's values win (matched case-insensitively) because the CDN
    signed the URL for that exact User-Agent/Referer combination.
    Invalid names and CR/LF in values are dropped/stripped.
    """
    merged = dict(DEFAULT_MEDIA_HEADERS)
    for name, value in (fmt.get("http_headers") or {}).items():
        if not _HEADER_NAME_RE.match(str(name)):
            continue
        for existing in list(merged):
            if existing.lower() == name.lower():
                del merged[existing]
        merged[name] = _clean_header_value(value)
    return merged


def is_hls_format(fmt: dict[str, Any]) -> bool:
    protocol = (fmt.get("protocol") or "").lower()
    if protocol.startswith("m3u8"):
        return True
    url_path = (fmt.get("url") or "").split("?", 1)[0].lower()
    return url_path.endswith(".m3u8")


def find_hls_fallback(
    formats: list[dict[str, Any]], fmt: dict[str, Any]
) -> dict[str, Any] | None:
    """HLS format at the same height/quality as ``fmt``, if one exists.

    The progressive CDN URLs are IP-bound and sometimes rejected
    (HTTP 474) from a different egress than the extractor used; the
    matching HLS playlist is not, so it is the fallback path.
    """
    candidates = [f for f in formats if is_hls_format(f)]
    if fmt.get("height"):
        same = [f for f in candidates if f.get("height") == fmt["height"]]
    else:
        same = [f for f in candidates if f.get("quality") == fmt.get("quality")]
    if not same:
        return None
    return max(same, key=lambda f: _coerce_number(f.get("tbr")) or 0)


def _normalize_format(fmt: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_id": str(fmt.get("format_id") or ""),
        "quality": _quality_label(fmt),
        "height": _coerce_number(fmt.get("height")),
        "width": _coerce_number(fmt.get("width")),
        "ext": _sanitize_ext(fmt.get("ext")),
        "protocol": _coerce_str(fmt.get("protocol")),
        "filesize": _coerce_number(
            fmt.get("filesize") or fmt.get("filesize_approx")
        ),
        "tbr": _coerce_number(fmt.get("tbr")),
        "url": fmt["url"],
        "http_headers": _http_headers(fmt, info),
    }


def normalize_info(info: dict[str, Any], page_url: str) -> dict[str, Any]:
    """Turn a raw yt-dlp info dict into the API response shape."""
    formats: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for fmt in info.get("formats") or []:
        if not isinstance(fmt, dict) or not fmt.get("url"):
            continue
        # Skip audio-only and storyboard entries.
        if fmt.get("vcodec") in (None, "none") and not _coerce_number(
            fmt.get("height")
        ):
            continue
        key = (fmt.get("format_id"), fmt.get("height"), fmt.get("ext"))
        if key in seen:
            continue
        seen.add(key)
        formats.append(_normalize_format(fmt, info))
    if not formats and info.get("url"):
        fallback = dict(info)
        fallback.setdefault("format_id", "best")
        formats.append(_normalize_format(fallback, info))
    formats.sort(key=lambda f: (f["height"] or 0, f["tbr"] or 0))
    return {
        "id": _coerce_str(info.get("id")) or info.get("id"),
        "title": _coerce_str(info.get("title")) or "Untitled",
        "duration": _coerce_number(info.get("duration")),
        "thumbnail": _coerce_str(info.get("thumbnail")),
        "uploader": _coerce_str(info.get("uploader")),
        "view_count": _coerce_number(info.get("view_count")),
        "webpage_url": _coerce_str(info.get("webpage_url")) or page_url,
        "formats": formats,
    }


def pick_format(
    formats: list[dict[str, Any]],
    quality: str | None = None,
    format_id: str | None = None,
) -> dict[str, Any] | None:
    """Choose a format by id, by requested quality, or best available.

    ``quality`` is a height (``720`` / ``720p``: best at or below, or
    the lowest available if all are above) or an exact quality label.
    An unparseable quality raises InvalidQualityError instead of
    silently returning the best format.
    """
    if not formats:
        return None
    if format_id:
        for fmt in formats:
            if fmt["format_id"] == format_id:
                return fmt
        return None
    # Prefer progressive mp4 over HLS playlists for the byte pipe.
    progressive = [
        f for f in formats if (f.get("protocol") or "").startswith("http")
    ] or formats
    if quality:
        wanted = quality.strip().lower()
        numeric = re.fullmatch(r"(\d+)p?", wanted)
        if numeric:
            target = int(numeric.group(1))
            at_or_below = [
                f for f in progressive if (f.get("height") or 0) <= target
            ]
            if at_or_below:
                return max(at_or_below, key=lambda f: f.get("height") or 0)
            return min(progressive, key=lambda f: f.get("height") or 0)
        for fmt in progressive:
            if fmt["quality"].lower() == wanted:
                return fmt
        raise InvalidQualityError(
            "quality must be a height like 720 or 720p, or a quality "
            "label from /api/resolve"
        )
    return max(progressive, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))


class Extractor(Protocol):
    async def extract(self, url: str) -> dict[str, Any]:
        ...


class YtDlpExtractor:
    """Resolve a video page with yt-dlp, off the event loop.

    Runs in a bounded thread pool behind a semaphore: a timed-out
    extraction keeps its thread until yt-dlp returns (threads cannot
    be killed), but the number of concurrent extractions — and thus
    threads and outbound connections — is capped.
    """

    def __init__(
        self,
        timeout_seconds: float = 30.0,
        no_check_certificates: bool = False,
        max_concurrency: int = 4,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.no_check_certificates = no_check_certificates
        self.max_concurrency = max(1, max_concurrency)
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_concurrency, thread_name_prefix="yt-dlp"
        )
        self._semaphore: asyncio.Semaphore | None = None
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self.max_concurrency)
            self._semaphore_loop = loop
        return self._semaphore

    def _extract_sync(self, url: str) -> dict[str, Any]:
        import yt_dlp

        options = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": self.timeout_seconds,
            "retries": 2,
            "extractor_retries": 2,
            "nocheckcertificate": self.no_check_certificates,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            message = str(exc).lower()
            if any(p.search(message) for p in _NOT_FOUND_PATTERNS):
                raise VideoNotFoundError(
                    "video is private, removed, or unavailable"
                ) from exc
            # Detail (which may contain signed URLs) stays in the log.
            logger.warning("extractor failed for %s: %s", url, exc)
            raise ExtractorError("extractor failed") from exc
        except Exception as exc:  # yt-dlp raises a variety of types
            logger.warning("extractor failed for %s: %s", url, exc)
            raise ExtractorError("extractor failed") from exc
        if not info:
            raise VideoNotFoundError("video is private, removed, or unavailable")
        return normalize_info(info, url)

    async def extract(self, url: str) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        async with self._get_semaphore():
            try:
                return await asyncio.wait_for(
                    loop.run_in_executor(self._executor, self._extract_sync, url),
                    timeout=self.timeout_seconds + 15,
                )
            except asyncio.TimeoutError as exc:
                raise ExtractorError("extractor timed out") from exc
