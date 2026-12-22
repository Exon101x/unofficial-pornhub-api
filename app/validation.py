"""URL validation for PornHub video page URLs.

Only pornhub.com / pornhub.org and their subdomains (country mirrors
such as www.pornhub.com, de.pornhub.com, www.pornhub.org) with a
/view_video.php?viewkey=... path are accepted. Everything else is
rejected before any network access happens, which keeps the resolver
and the streaming proxy from being pointed at arbitrary sites.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_VIEWKEY_RE = re.compile(r"^[A-Za-z0-9_-]{5,64}$")


class InvalidUrlError(ValueError):
    """Raised when a URL is not an accepted PornHub video page URL."""


def validate_video_url(url: str) -> str:
    """Return the normalized URL, or raise InvalidUrlError."""
    if not isinstance(url, str) or not url.strip():
        raise InvalidUrlError("url is required")
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidUrlError("url must start with http:// or https://")
    host = (parsed.hostname or "").lower()
    if host not in ("pornhub.com", "pornhub.org") and not host.endswith(
        (".pornhub.com", ".pornhub.org")
    ):
        raise InvalidUrlError(
            "only pornhub.com / pornhub.org video page URLs are accepted"
        )
    if parsed.username or parsed.password:
        raise InvalidUrlError("URLs with embedded credentials are not accepted")
    if parsed.path.rstrip("/") != "/view_video.php":
        raise InvalidUrlError(
            "expected a video page URL like "
            "https://www.pornhub.com/view_video.php?viewkey=..."
        )
    viewkeys = parse_qs(parsed.query).get("viewkey", [])
    if not viewkeys or not _VIEWKEY_RE.match(viewkeys[0]):
        raise InvalidUrlError("missing or invalid viewkey parameter")
    # Normalize to https on the canonical host, keeping only the viewkey.
    return f"https://www.pornhub.com/view_video.php?viewkey={viewkeys[0]}"


# Media URLs returned by the extractor must live on PornHub's own CDN
# domains. This is the SSRF guard for the streaming proxy: even if the
# extractor were tricked into returning an internal address, the proxy
# refuses to fetch it.
_MEDIA_HOST_SUFFIXES = (".phncdn.com", ".pornhub.com", ".pornhubpremium.com")


def validate_media_url(url: str) -> str:
    """Return the media URL if it is safe for the proxy to fetch."""
    parsed = urlparse(url or "")
    if parsed.scheme != "https":
        raise InvalidUrlError("extractor returned a non-https media URL")
    host = (parsed.hostname or "").lower()
    if not any(host.endswith(suffix) for suffix in _MEDIA_HOST_SUFFIXES):
        raise InvalidUrlError(
            "extractor returned a media URL outside the PornHub CDN"
        )
    return url
