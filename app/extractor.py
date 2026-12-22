"""yt-dlp backed extractor.

The extractor is a small object with one method, ``extract(url) -> dict``,
so tests can substitute a fake and never touch the network.
"""
from __future__ import annotations

import asyncio
from typing import Any, Protocol


class VideoNotFoundError(Exception):
    """The video is private, removed, or otherwise unavailable (404)."""


class ExtractorError(Exception):
    """The extractor failed for an upstream reason (502)."""


_NOT_FOUND_HINTS = (
    "private video",
    "video is unavailable",
    "this video is unavailable",
    "removed",
    "not found",
    "404",
    "members only",
    "login required",
    "sign in",
    "age",
)


def _quality_label(fmt: dict[str, Any]) -> str:
    height = fmt.get("height")
    if height:
        return f"{height}p"
    return str(fmt.get("format_note") or fmt.get("format_id") or "unknown")


def _http_headers(fmt: dict[str, Any], info: dict[str, Any]) -> dict[str, str]:
    """Headers yt-dlp says the CDN expects for this format.

    Kept whole internally (the streamer sends them upstream, Cookie
    included); ``public_info`` strips Cookie before anything is
    returned to API clients.
    """
    headers = fmt.get("http_headers") or info.get("http_headers") or {}
    return {str(k): str(v) for k, v in headers.items() if v is not None}


def public_info(info: dict[str, Any]) -> dict[str, Any]:
    """Copy of a resolved info dict safe to return to clients.

    The only redaction is the Cookie header inside each format's
    http_headers: it is a credential for the CDN, not something API
    clients need. Other headers stay, since direct-link users may
    need the Referer/User-Agent the CDN expects.
    """
    formats = []
    for fmt in info.get("formats") or []:
        fmt = dict(fmt)
        headers = fmt.get("http_headers")
        if headers:
            fmt["http_headers"] = {
                k: v for k, v in headers.items() if k.lower() != "cookie"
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
    """
    merged = dict(DEFAULT_MEDIA_HEADERS)
    for name, value in (fmt.get("http_headers") or {}).items():
        for existing in list(merged):
            if existing.lower() == name.lower():
                del merged[existing]
        merged[name] = value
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
    return max(same, key=lambda f: f.get("tbr") or 0)


def normalize_info(info: dict[str, Any], page_url: str) -> dict[str, Any]:
    """Turn a raw yt-dlp info dict into the API response shape."""
    formats: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for fmt in info.get("formats") or []:
        url = fmt.get("url")
        if not url:
            continue
        # Skip audio-only and storyboard entries.
        if fmt.get("vcodec") in (None, "none") and not fmt.get("height"):
            continue
        key = (fmt.get("format_id"), fmt.get("height"), fmt.get("ext"))
        if key in seen:
            continue
        seen.add(key)
        formats.append(
            {
                "format_id": str(fmt.get("format_id") or ""),
                "quality": _quality_label(fmt),
                "height": fmt.get("height"),
                "width": fmt.get("width"),
                "ext": fmt.get("ext"),
                "protocol": fmt.get("protocol"),
                "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
                "tbr": fmt.get("tbr"),
                "url": url,
                "http_headers": _http_headers(fmt, info),
            }
        )
    if not formats and info.get("url"):
        formats.append(
            {
                "format_id": str(info.get("format_id") or "best"),
                "quality": _quality_label(info),
                "height": info.get("height"),
                "width": info.get("width"),
                "ext": info.get("ext"),
                "protocol": info.get("protocol"),
                "filesize": info.get("filesize") or info.get("filesize_approx"),
                "tbr": info.get("tbr"),
                "url": info["url"],
                "http_headers": _http_headers(info, info),
            }
        )
    formats.sort(key=lambda f: (f["height"] or 0, f["tbr"] or 0))
    return {
        "id": info.get("id"),
        "title": info.get("title") or "Untitled",
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "uploader": info.get("uploader"),
        "view_count": info.get("view_count"),
        "webpage_url": info.get("webpage_url") or page_url,
        "formats": formats,
    }


def pick_format(
    formats: list[dict[str, Any]],
    quality: str | None = None,
    format_id: str | None = None,
) -> dict[str, Any] | None:
    """Choose a format by id, by requested quality, or best available."""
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
        wanted = quality.strip().lower().rstrip("p")
        if wanted.isdigit():
            target = int(wanted)
            at_or_below = [
                f for f in progressive if (f.get("height") or 0) <= target
            ]
            if at_or_below:
                return max(at_or_below, key=lambda f: f.get("height") or 0)
            return min(progressive, key=lambda f: f.get("height") or 0)
        for fmt in progressive:
            if fmt["quality"].lower() == quality.strip().lower():
                return fmt
    return max(progressive, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))


class Extractor(Protocol):
    async def extract(self, url: str) -> dict[str, Any]:
        ...


class YtDlpExtractor:
    """Resolve a video page with yt-dlp, off the event loop."""

    def __init__(
        self, timeout_seconds: float = 30.0, no_check_certificates: bool = False
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.no_check_certificates = no_check_certificates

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
            if any(hint in message for hint in _NOT_FOUND_HINTS):
                raise VideoNotFoundError(
                    "video is private, removed, or unavailable"
                ) from exc
            raise ExtractorError(f"extractor failed: {exc}") from exc
        except Exception as exc:  # yt-dlp raises a variety of types
            raise ExtractorError(f"extractor failed: {exc}") from exc
        if not info:
            raise VideoNotFoundError("video is private, removed, or unavailable")
        return normalize_info(info, url)

    async def extract(self, url: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._extract_sync, url),
                timeout=self.timeout_seconds + 15,
            )
        except asyncio.TimeoutError as exc:
            raise ExtractorError("extractor timed out") from exc
