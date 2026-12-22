"""Shared fixtures: fake extractor and fake media fetcher, no network."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import pytest
from fastapi.testclient import TestClient

from pornhubdl.config import Settings
from pornhubdl.hls import HlsStreamError
from pornhubdl.main import create_app

PAGE_URL = "https://www.pornhub.com/view_video.php?viewkey=ph123abc456"
MEDIA_BYTES = b"0123456789abcdef" * 64  # 1024 bytes


class FakeExtractor:
    async def extract(self, url: str) -> dict[str, Any]:
        return {
            "id": "ph123abc456",
            "title": "Example Video",
            "duration": 612,
            "thumbnail": "https://ei.phncdn.com/thumb.jpg",
            "uploader": "example",
            "view_count": 12345,
            "webpage_url": url,
            "formats": [
                {
                    "format_id": "360",
                    "quality": "360p",
                    "height": 360,
                    "width": 640,
                    "ext": "mp4",
                    "protocol": "https",
                    "filesize": 512,
                    "tbr": 800,
                    "url": "https://ev.phncdn.com/video_360.mp4",
                },
                {
                    "format_id": "720",
                    "quality": "720p",
                    "height": 720,
                    "width": 1280,
                    "ext": "mp4",
                    "protocol": "https",
                    "filesize": 1024,
                    "tbr": 2000,
                    "url": "https://ev.phncdn.com/video_720.mp4",
                },
            ],
        }


class FakeResponse:
    def __init__(self, status_code: int, headers: dict[str, str], body: bytes):
        self.status_code = status_code
        self.headers = headers
        self._body = body

    async def aiter_bytes(self, chunk_size: int = 65536) -> AsyncIterator[bytes]:
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i : i + chunk_size]


class FakeMediaFetcher:
    """Honours Range like a real CDN would."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str]]] = []

    @asynccontextmanager
    async def open(self, url: str, headers: dict[str, str]):
        self.requests.append((url, dict(headers)))
        range_header = headers.get("Range", "")
        if range_header.startswith("bytes="):
            start_s, _, end_s = range_header[6:].partition("-")
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else len(MEDIA_BYTES) - 1
            end = min(end, len(MEDIA_BYTES) - 1)
            body = MEDIA_BYTES[start : end + 1]
            yield FakeResponse(
                206,
                {
                    "content-type": "video/mp4",
                    "content-length": str(len(body)),
                    "content-range": f"bytes {start}-{end}/{len(MEDIA_BYTES)}",
                },
                body,
            )
        else:
            yield FakeResponse(
                200,
                {
                    "content-type": "video/mp4",
                    "content-length": str(len(MEDIA_BYTES)),
                },
                MEDIA_BYTES,
            )


HLS_BYTES = b"fragmented-mp4-from-hls" * 16


class RejectingMediaFetcher(FakeMediaFetcher):
    """CDN that rejects progressive mp4 URLs the way the live one does
    from a different egress: HTTP 474 Unauthorized."""

    @asynccontextmanager
    async def open(self, url: str, headers: dict[str, str]):
        self.requests.append((url, dict(headers)))
        yield FakeResponse(474, {"content-type": "text/plain"}, b"unauthorized")


class FakeHlsStreamer:
    """Stands in for ffmpeg: records calls, yields canned MP4 bytes."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.open_calls: list[tuple[str, dict[str, str]]] = []
        self.download_calls: list[tuple[str, dict[str, str], Any]] = []

    @asynccontextmanager
    async def open(self, url: str, headers: dict[str, str]):
        self.open_calls.append((url, dict(headers)))
        if self.error is not None:
            raise self.error

        async def body() -> AsyncIterator[bytes]:
            yield HLS_BYTES[:100]
            yield HLS_BYTES[100:]

        yield body()

    async def download(self, url: str, headers: dict[str, str], path: Any):
        self.download_calls.append((url, dict(headers), path))
        if self.error is not None:
            raise self.error
        path.write_bytes(HLS_BYTES)
        return path


def make_client(
    extractor: Any | None = None,
    media_fetcher: Any | None = None,
    hls_streamer: Any | None = None,
    **settings_kwargs: Any,
) -> TestClient:
    settings = Settings(cache_ttl_seconds=0, **settings_kwargs)
    app = create_app(
        settings=settings,
        extractor=extractor or FakeExtractor(),
        media_fetcher=media_fetcher or FakeMediaFetcher(),
        hls_streamer=hls_streamer or FakeHlsStreamer(),
    )
    return TestClient(app)


@pytest.fixture()
def client() -> TestClient:
    return make_client()
