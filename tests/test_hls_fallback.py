"""HLS fallback: progressive URLs are IP-bound and the live CDN
rejects them (HTTP 474) from a different egress, while the matching
HLS playlist fetches fine. These tests mock the extractor, the media
fetcher, and the ffmpeg streamer — no network, no real ffmpeg.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from pornhubdl.cli import _download
from pornhubdl.config import Settings
from pornhubdl.extractor import (
    ExtractorError,
    find_hls_fallback,
    is_hls_format,
    media_headers,
    normalize_info,
)
from pornhubdl.hls import FfmpegHlsStreamer, HlsStreamError, build_ffmpeg_args
from tests.conftest import (
    HLS_BYTES,
    PAGE_URL,
    FakeHlsStreamer,
    FakeMediaFetcher,
    RejectingMediaFetcher,
    make_client,
)

CDN_HEADERS = {
    "User-Agent": "yt-dlp-agent/1.0",
    "Referer": "https://www.pornhub.com/view_video.php?viewkey=ph123abc456",
    "Origin": "https://www.pornhub.com",
    "Cookie": "session=secret-value",
}


def _fmt(format_id: str, height: int, protocol: str, ext: str) -> dict[str, Any]:
    host = "ev.phncdn.com" if protocol == "https" else "hv-h.phncdn.com"
    url_ext = "mp4" if protocol == "https" else "m3u8"
    return {
        "format_id": format_id,
        "quality": f"{height}p",
        "height": height,
        "width": height * 16 // 9,
        "ext": ext,
        "protocol": protocol,
        "filesize": 1024,
        "tbr": 2000,
        "url": f"https://{host}/video_{format_id}.{url_ext}",
        "http_headers": dict(CDN_HEADERS),
    }


class HlsExtractor:
    """Like the live resolve: progressive mp4 + HLS per quality."""

    async def extract(self, url: str) -> dict[str, Any]:
        return {
            "id": "ph123abc456",
            "title": "Example Video",
            "duration": 612,
            "thumbnail": None,
            "uploader": "example",
            "view_count": 1,
            "webpage_url": url,
            "formats": [
                _fmt("720", 720, "https", "mp4"),
                _fmt("720-hls", 720, "m3u8_native", "mp4"),
                _fmt("1080", 1080, "https", "mp4"),
                _fmt("1080-hls", 1080, "m3u8_native", "mp4"),
            ],
        }


# -- http_headers propagation ----------------------------------------------

def test_normalize_info_carries_http_headers() -> None:
    info = normalize_info(
        {
            "id": "x",
            "title": "T",
            "http_headers": {"User-Agent": "info-level"},
            "formats": [
                {
                    "format_id": "720",
                    "height": 720,
                    "ext": "mp4",
                    "protocol": "https",
                    "vcodec": "avc1",
                    "url": "https://ev.phncdn.com/v.mp4",
                    "http_headers": dict(CDN_HEADERS),
                },
                {
                    "format_id": "720-hls",
                    "height": 720,
                    "ext": "mp4",
                    "protocol": "m3u8_native",
                    "vcodec": "avc1",
                    "url": "https://hv-h.phncdn.com/v.m3u8",
                    # No per-format headers: fall back to info-level.
                },
            ],
        },
        PAGE_URL,
    )
    by_id = {f["format_id"]: f for f in info["formats"]}
    assert by_id["720"]["http_headers"] == CDN_HEADERS
    assert by_id["720-hls"]["http_headers"] == {"User-Agent": "info-level"}


def test_resolve_strips_cookie_but_keeps_other_headers() -> None:
    client = make_client(extractor=HlsExtractor())
    res = client.get("/api/resolve", params={"url": PAGE_URL})
    assert res.status_code == 200
    assert "secret-value" not in res.text
    for fmt in res.json()["formats"]:
        headers = fmt["http_headers"]
        assert "Cookie" not in headers
        assert headers["User-Agent"] == "yt-dlp-agent/1.0"
        assert headers["Referer"].startswith("https://www.pornhub.com/")


def test_stream_sends_format_http_headers_upstream() -> None:
    fetcher = FakeMediaFetcher()
    client = make_client(extractor=HlsExtractor(), media_fetcher=fetcher)
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 200
    _, sent = fetcher.requests[0]
    # yt-dlp's headers win over the defaults, Cookie included upstream.
    assert sent["User-Agent"] == "yt-dlp-agent/1.0"
    assert sent["Cookie"] == "session=secret-value"
    assert sent["Origin"] == "https://www.pornhub.com"


def test_media_headers_merge_is_case_insensitive() -> None:
    merged = media_headers({"http_headers": {"user-agent": "custom"}})
    assert merged["user-agent"] == "custom"
    assert "User-Agent" not in merged
    assert merged["Referer"] == "https://www.pornhub.com/"


# -- fallback selection ------------------------------------------------------

def test_find_hls_fallback_matches_height() -> None:
    formats = [
        _fmt("720", 720, "https", "mp4"),
        _fmt("480-hls", 480, "m3u8_native", "mp4"),
        _fmt("720-hls", 720, "m3u8_native", "mp4"),
    ]
    fallback = find_hls_fallback(formats, formats[0])
    assert fallback is not None and fallback["format_id"] == "720-hls"
    # No HLS at the requested height -> no fallback.
    assert find_hls_fallback(formats, _fmt("1080", 1080, "https", "mp4")) is None
    assert is_hls_format(formats[2]) and not is_hls_format(formats[0])


def test_stream_progressive_474_falls_back_to_hls() -> None:
    fetcher = RejectingMediaFetcher()
    streamer = FakeHlsStreamer()
    client = make_client(
        extractor=HlsExtractor(), media_fetcher=fetcher, hls_streamer=streamer
    )
    res = client.get(
        "/api/stream",
        params={"url": PAGE_URL, "quality": "720"},
        headers={"Range": "bytes=10-19"},
    )
    # Range is ignored on the ffmpeg path: full 200, no Content-Range.
    assert res.status_code == 200
    assert res.content == HLS_BYTES
    assert res.headers["content-type"] == "video/mp4"
    assert res.headers["accept-ranges"] == "none"
    assert "content-range" not in res.headers
    assert 'filename="Example_Video_720p.mp4"' in res.headers["content-disposition"]
    # Progressive was tried first, then the same-quality playlist.
    assert fetcher.requests[0][0].endswith("video_720.mp4")
    assert len(streamer.open_calls) == 1
    playlist_url, sent_headers = streamer.open_calls[0]
    assert playlist_url.endswith("video_720-hls.m3u8")
    assert sent_headers["Referer"].startswith("https://www.pornhub.com/")


def test_stream_explicit_hls_format_id_uses_ffmpeg_directly() -> None:
    fetcher = FakeMediaFetcher()
    streamer = FakeHlsStreamer()
    client = make_client(
        extractor=HlsExtractor(), media_fetcher=fetcher, hls_streamer=streamer
    )
    res = client.get(
        "/api/stream", params={"url": PAGE_URL, "format_id": "1080-hls"}
    )
    assert res.status_code == 200
    assert res.content == HLS_BYTES
    assert fetcher.requests == []  # progressive path never touched
    assert streamer.open_calls[0][0].endswith("video_1080-hls.m3u8")
    assert "1080p" in res.headers["content-disposition"]


def test_stream_474_without_hls_fallback_is_502() -> None:
    # Default FakeExtractor has progressive formats only.
    client = make_client(media_fetcher=RejectingMediaFetcher())
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "upstream_failed"
    assert "474" in res.json()["error"]["message"]


def test_stream_ffmpeg_failure_is_502() -> None:
    streamer = FakeHlsStreamer(error=HlsStreamError("ffmpeg is not installed"))
    client = make_client(
        extractor=HlsExtractor(),
        media_fetcher=RejectingMediaFetcher(),
        hls_streamer=streamer,
    )
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "upstream_failed"


# -- ffmpeg argv / streamer unit behaviour -----------------------------------

def test_build_ffmpeg_args() -> None:
    args = build_ffmpeg_args(
        "https://hv-h.phncdn.com/v.m3u8",
        dict(CDN_HEADERS),
        "pipe:1",
        no_check_certificates=True,
        proxy="http://proxy:3128",
    )
    joined = " ".join(args)
    assert "-tls_verify 0" in joined
    assert "-http_proxy http://proxy:3128" in joined
    assert "-c copy" in joined
    assert "-movflags frag_keyframe+empty_moov+default_base_moof" in joined
    assert args[-3:] == ["-f", "mp4", "pipe:1"]
    assert "Referer: https://www.pornhub.com/" in joined
    assert "Origin: https://www.pornhub.com" in joined
    assert "-user_agent yt-dlp-agent/1.0" in joined
    # The Cookie never reaches the ffmpeg argument list.
    assert "secret-value" not in joined


def test_ffmpeg_missing_raises_hls_error() -> None:
    streamer = FfmpegHlsStreamer(ffmpeg_path="/nonexistent/ffmpeg")

    async def attempt() -> None:
        async with streamer.open("https://hv-h.phncdn.com/v.m3u8", {}):
            pass

    with pytest.raises(HlsStreamError, match="not installed"):
        asyncio.run(attempt())


# -- CLI download fallback -----------------------------------------------------

def test_cli_download_474_falls_back_to_hls(tmp_path) -> None:
    streamer = FakeHlsStreamer()
    seen: list[tuple[str, dict[str, str]]] = []

    async def rejecting(url, headers, path, settings) -> int:
        seen.append((url, headers))
        return 474

    out = tmp_path / "video.mp4"
    path = asyncio.run(
        _download(
            PAGE_URL,
            "720",
            str(out),
            extractor=HlsExtractor(),
            hls_streamer=streamer,
            progressive_downloader=rejecting,
            settings=Settings(),
        )
    )
    assert path == out
    assert out.read_bytes() == HLS_BYTES
    assert seen[0][0].endswith("video_720.mp4")
    assert seen[0][1]["Cookie"] == "session=secret-value"
    assert len(streamer.download_calls) == 1
    assert streamer.download_calls[0][0].endswith("video_720-hls.m3u8")


def test_cli_download_474_without_fallback_raises(tmp_path) -> None:
    class ProgressiveOnly:
        async def extract(self, url: str) -> dict[str, Any]:
            return {
                "id": "x",
                "title": "T",
                "formats": [_fmt("720", 720, "https", "mp4")],
            }

    async def rejecting(url, headers, path, settings) -> int:
        return 474

    with pytest.raises(ExtractorError, match="474"):
        asyncio.run(
            _download(
                PAGE_URL,
                "720",
                str(tmp_path / "video.mp4"),
                extractor=ProgressiveOnly(),
                hls_streamer=FakeHlsStreamer(),
                progressive_downloader=rejecting,
                settings=Settings(),
            )
        )
