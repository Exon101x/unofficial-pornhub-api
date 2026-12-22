"""Shared media fetching: one httpx client construction, manual
redirect handling with per-hop SSRF re-validation.

Both the API stream proxy and the CLI download use this, so their
proxy/TLS/redirect behaviour cannot drift apart. Redirects are
followed manually (at most ``MAX_REDIRECTS`` hops) and every hop is
run through ``validate_media_url`` — letting httpx follow redirects
automatically would let a CDN response bounce the proxy to an
internal address, defeating the media URL guard. Credential headers
are dropped when a redirect crosses to a different host.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urljoin, urlparse

import httpx

from .validation import InvalidUrlError, validate_media_url

MAX_REDIRECTS = 3
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
# Never forwarded to a different host on redirect.
_SENSITIVE_HEADERS = {"cookie", "authorization", "proxy-authorization"}


def make_media_client(
    timeout_seconds: float,
    no_check_certificates: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """httpx client for CDN fetches.

    ``trust_env=False``: some environments export NO_PROXY patterns
    httpx cannot parse. The https proxy is passed explicitly instead.
    The read timeout is an idle timeout between chunks, so a stalled
    upstream cannot hang a stream forever.
    """
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    return httpx.AsyncClient(
        timeout=httpx.Timeout(
            timeout_seconds, connect=timeout_seconds, read=timeout_seconds
        ),
        follow_redirects=False,
        trust_env=False,
        proxy=(proxy or None) if transport is None else None,
        verify=not no_check_certificates,
        transport=transport,
    )


@asynccontextmanager
async def open_media_stream(
    client: httpx.AsyncClient, url: str, headers: dict[str, str]
) -> AsyncIterator[httpx.Response]:
    """GET ``url``, following validated redirects, streaming the body.

    Raises InvalidUrlError if the initial URL or any redirect hop is
    outside the PornHub CDN, httpx.HTTPError on network failure.
    """
    current_url = validate_media_url(url)
    current_headers = dict(headers)
    for hop in range(MAX_REDIRECTS + 1):
        request = client.build_request("GET", current_url, headers=current_headers)
        response = await client.send(request, stream=True)
        if response.status_code not in _REDIRECT_STATUSES:
            try:
                yield response
            finally:
                await response.aclose()
            return
        location = response.headers.get("location")
        await response.aclose()
        if not location or hop == MAX_REDIRECTS:
            raise InvalidUrlError("media host returned too many redirects")
        next_url = validate_media_url(urljoin(current_url, location))
        if urlparse(next_url).hostname != urlparse(current_url).hostname:
            current_headers = {
                k: v
                for k, v in current_headers.items()
                if k.lower() not in _SENSITIVE_HEADERS
            }
        current_url = next_url
    raise InvalidUrlError("media host returned too many redirects")  # pragma: no cover
