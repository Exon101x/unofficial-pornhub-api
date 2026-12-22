"""Command line entry point.

Examples:
    python -m pornhubdl.cli serve
    python -m pornhubdl.cli resolve "https://www.pornhub.com/view_video.php?viewkey=..."
    python -m pornhubdl.cli download "<url>" --quality 720 -o video.mp4

Downloads try the progressive mp4 first; if the CDN rejects it
(the signed URLs are IP-bound, observed as HTTP 474 from a different
egress) and an HLS format exists at the same quality, the download
falls back to remuxing the HLS playlist with ffmpeg. Downloads land
in a ``.part`` file and are renamed into place only on success, so a
failed attempt never leaves a truncated file that looks complete and
never clobbers an existing file before the new one is ready.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .extractor import (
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
from .validation import InvalidUrlError, validate_media_url, validate_video_url

logger = logging.getLogger(__name__)

# (media_url, headers, path, settings) -> HTTP status; writes the file
# only on a 200. Injectable so tests can simulate a CDN rejection.
ProgressiveDownloader = Callable[
    [str, dict[str, str], Path, Settings], Awaitable[int]
]


async def _resolve(url: str, extractor: Any | None = None) -> dict:
    normalized = validate_video_url(url)
    if extractor is None:
        settings = Settings.from_env()
        extractor = YtDlpExtractor(
            settings.extract_timeout_seconds,
            settings.no_check_certificates,
            max_concurrency=settings.extractor_max_concurrency,
        )
    return await extractor.extract(normalized)


async def _download_progressive(
    media_url: str, headers: dict[str, str], path: Path, settings: Settings
) -> int:
    # Same client/redirect validation as the API stream proxy.
    async with make_media_client(
        settings.upstream_timeout_seconds, settings.no_check_certificates
    ) as client:
        async with open_media_stream(client, media_url, headers) as response:
            if response.status_code != 200:
                return response.status_code
            with path.open("wb") as fh:
                async for chunk in response.aiter_bytes(64 * 1024):
                    fh.write(chunk)
    return 200


async def _download(
    url: str,
    quality: str | None,
    output: str | None,
    *,
    extractor: Any | None = None,
    hls_streamer: Any | None = None,
    progressive_downloader: ProgressiveDownloader | None = None,
    settings: Settings | None = None,
) -> Path:
    settings = settings or Settings.from_env()
    info = await _resolve(url, extractor=extractor)
    fmt = pick_format(info["formats"], quality=quality)
    if fmt is None:
        raise ExtractorError("no playable format found")
    streamer = hls_streamer or FfmpegHlsStreamer(
        no_check_certificates=settings.no_check_certificates
    )

    def final_path(f: dict, ext: str | None) -> Path:
        if output:
            return Path(output)
        return Path(safe_filename(info.get("title") or "video", f["quality"], ext))

    async def via_hls(hls_fmt: dict) -> Path:
        playlist_url = validate_media_url(hls_fmt["url"])
        path = final_path(hls_fmt, "mp4")
        part = path.with_name(path.name + ".part")
        try:
            await streamer.download(
                playlist_url, media_headers(hls_fmt), part
            )
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        part.replace(path)
        return path

    if is_hls_format(fmt):
        return await via_hls(fmt)

    media_url = validate_media_url(fmt["url"])
    path = final_path(fmt, fmt.get("ext"))
    part = path.with_name(path.name + ".part")
    download_progressive = progressive_downloader or _download_progressive
    try:
        status = await download_progressive(
            media_url, media_headers(fmt), part, settings
        )
    except (httpx.HTTPError, InvalidUrlError) as exc:
        part.unlink(missing_ok=True)
        logger.warning("media fetch failed: %s", exc)
        if fallback := find_hls_fallback(info["formats"], fmt):
            return await via_hls(fallback)
        raise ExtractorError("media fetch failed") from exc
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if status != 200:
        part.unlink(missing_ok=True)
        if status == 474 or status >= 500:
            if fallback := find_hls_fallback(info["formats"], fmt):
                return await via_hls(fallback)
        raise ExtractorError(f"media host returned HTTP {status}")
    part.replace(path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pornhubdl")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    resolve = sub.add_parser("resolve", help="resolve a video page to JSON")
    resolve.add_argument("url")

    download = sub.add_parser("download", help="download a video")
    download.add_argument("url")
    download.add_argument("--quality", default=None, help="e.g. 720 or 1080")
    download.add_argument("-o", "--output", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            import uvicorn

            settings = Settings.from_env()
            uvicorn.run(
                "pornhubdl.main:app",
                host=args.host or settings.host,
                port=args.port or settings.port,
            )
            return 0
        if args.command == "resolve":
            # Same redaction as /api/resolve: no credential headers.
            print(json.dumps(public_info(asyncio.run(_resolve(args.url))), indent=2))
            return 0
        path = asyncio.run(_download(args.url, args.quality, args.output))
        print(f"saved {path} ({path.stat().st_size} bytes)")
        return 0
    except (
        InvalidUrlError,
        InvalidQualityError,
        VideoNotFoundError,
        ExtractorError,
        HlsStreamError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
