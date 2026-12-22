"""URL validation for PornHub video page and CDN media URLs.

Only pornhub.com / pornhub.org and their subdomains (country mirrors
such as www.pornhub.com, de.pornhub.com, www.pornhub.org) with a
/view_video.php?viewkey=... path are accepted as page URLs. Media
URLs must be HTTPS on PornHub's own CDN domains, with no embedded
credentials and no non-standard port. Everything else is rejected
before any network access happens, which keeps the resolver and the
streaming proxy from being pointed at arbitrary sites. Redirect hops
are re-validated by the media fetcher (see pornhubdl/media.py).
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_VIEWKEY_RE = re.compile(r"^[A-Za-z0-9_-]{5,64}$")
_PAGE_HOSTS = ("pornhub.com", "pornhub.org")


class InvalidUrlError(ValueError):
    """Raised when a URL is not an accepted PornHub video page URL."""


def _host_and_port(parsed) -> tuple[str, int | None]:
    try:
        port = parsed.port
    except ValueError:
        raise InvalidUrlError("URL has an invalid port") from None
    # A trailing dot is the same host (www.pornhub.com. == .com).
    return (parsed.hostname or "").lower().rstrip("."), port


def validate_video_url(url: str) -> str:
    """Return the normalized URL, or raise InvalidUrlError."""
    if not isinstance(url, str) or not url.strip():
        raise InvalidUrlError("url is required")
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidUrlError("url must start with http:// or https://")
    host, port = _host_and_port(parsed)
    if host not in _PAGE_HOSTS and not host.endswith(
        tuple(f".{h}" for h in _PAGE_HOSTS)
    ):
        raise InvalidUrlError(
            "only pornhub.com / pornhub.org video page URLs are accepted"
        )
    if parsed.username or parsed.password:
        raise InvalidUrlError("URLs with embedded credentials are not accepted")
    if port is not None and port not in (80, 443):
        raise InvalidUrlError("URLs with non-standard ports are not accepted")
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
# domains (apex or subdomain). This is the SSRF guard for the
# streaming proxy: even if the extractor were tricked into returning
# an internal address, the proxy refuses to fetch it. The fetcher
# re-runs this check on every redirect hop.
_MEDIA_HOSTS = (
    "phncdn.com",
    "pornhub.com",
    "pornhub.org",
    "pornhubpremium.com",
)


def validate_media_url(url: str) -> str:
    """Return the media URL if it is safe for the proxy to fetch."""
    parsed = urlparse(url or "")
    if parsed.scheme != "https":
        raise InvalidUrlError("extractor returned a non-https media URL")
    if parsed.username or parsed.password:
        raise InvalidUrlError(
            "extractor returned a media URL with embedded credentials"
        )
    host, port = _host_and_port(parsed)
    if port is not None and port != 443:
        raise InvalidUrlError(
            "extractor returned a media URL with a non-standard port"
        )
    if host not in _MEDIA_HOSTS and not host.endswith(
        tuple(f".{h}" for h in _MEDIA_HOSTS)
    ):
        raise InvalidUrlError(
            "extractor returned a media URL outside the PornHub CDN"
        )
    return url
