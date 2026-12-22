"""HLS delivery through ffmpeg.

Why this exists: the progressive mp4 URLs the extractor returns are
signed for the egress IP that resolved them. When this server fetches
from a different egress (a proxy, a second network interface), the CDN
rejects the fetch — observed live as HTTP 474 Unauthorized — even with
yt-dlp's exact headers. The HLS playlist for the same quality is not
IP-bound and fetches fine, so when the progressive path is rejected we
pipe the HLS stream through ``ffmpeg -c copy`` and serve fragmented
MP4, which players can start on before the whole file arrives.

The streamer is an injectable object (like the media fetcher) so tests
can substitute a fake and never spawn ffmpeg or touch the network.

Safety notes: ffmpeg is restricted to https/tls/tcp/crypto protocols
so a playlist cannot make it fetch file:// or internal http://
segment/key URIs; header values have CR/LF stripped so they cannot
inject extra headers; stderr is drained continuously (a full pipe
would deadlock ffmpeg mid-stream) and its detail — which can contain
signed segment URLs — is logged, never returned to clients.

One ffmpeg quirk, verified locally: ``-tls_verify 0`` is consumed by
the playlist fetch and is not propagated to segment fetches, which
verify against the system trust store. Behind a TLS-intercepting
proxy that means the proxy CA needs to be in the system store (the
usual setup, and why yt-dlp/httpx with their bundled certifi store
can need NO_CHECK_CERTIFICATES while ffmpeg does not).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Protocol

logger = logging.getLogger(__name__)

# Headers worth forwarding to ffmpeg's HTTP client. Anything else
# yt-dlp attached (notably Cookie) is deliberately not passed: the
# playlist does not need it, and it should not end up in a process
# argument list visible to other local users.
_FORWARDED_HEADERS = ("referer", "origin")


class HlsStreamError(Exception):
    """ffmpeg is missing, failed to start, or produced no output (502)."""


def _clean_value(value: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()


def _header_value(headers: dict[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name:
            cleaned = _clean_value(value)
            return cleaned or None
    return None


def build_ffmpeg_args(
    url: str,
    headers: dict[str, str],
    output: str,
    *,
    no_check_certificates: bool = False,
    proxy: str | None = None,
    fragmented: bool = True,
    max_seconds: float = 0.0,
) -> list[str]:
    """ffmpeg argv for remuxing an HLS playlist to MP4, stream copy.

    ``output`` is ``pipe:1`` for streaming to a client or a file path
    for CLI downloads. Fragmented MP4 is required for the pipe (a
    plain MP4 needs a seekable output for its moov atom); files get
    faststart instead.
    """
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if proxy:
        args += ["-http_proxy", proxy]
    if no_check_certificates and url.lower().startswith("https://"):
        # Only for TLS-intercepting proxies, mirroring
        # NO_CHECK_CERTIFICATES. (ffmpeg rejects -tls_verify for
        # plain-http inputs, where there is no TLS to verify anyway.)
        args += ["-tls_verify", "0"]
    forwarded = [
        f"{name.title()}: {value}"
        for name in _FORWARDED_HEADERS
        if (value := _header_value(headers, name))
    ]
    if forwarded:
        args += ["-headers", "\r\n".join(forwarded) + "\r\n"]
    if user_agent := _header_value(headers, "user-agent"):
        args += ["-user_agent", user_agent]
    args += ["-reconnect", "1", "-reconnect_streamed", "1",
             "-reconnect_delay_max", "5"]
    # The playlist is untrusted input: never let it name file://,
    # http:// (internal), or other protocols for segments/keys.
    args += ["-protocol_whitelist", "https,tls,tcp,crypto"]
    args += ["-i", url, "-c", "copy"]
    if max_seconds > 0:
        args += ["-t", str(max_seconds)]
    if fragmented:
        args += ["-movflags", "frag_keyframe+empty_moov+default_base_moof"]
    else:
        args += ["-movflags", "+faststart"]
    args += ["-f", "mp4", output]
    return args


class HlsStreamer(Protocol):
    def open(self, url: str, headers: dict[str, str]):
        """Async context manager yielding an async byte iterator."""
        ...

    async def download(
        self, url: str, headers: dict[str, str], path: Path
    ) -> Path:
        ...


class FfmpegHlsStreamer:
    """Real streamer: spawns ffmpeg per request/download."""

    def __init__(
        self,
        no_check_certificates: bool = False,
        ffmpeg_path: str = "ffmpeg",
        first_chunk_timeout_seconds: float = 30.0,
        max_seconds: float = 0.0,
    ) -> None:
        self.no_check_certificates = no_check_certificates
        self.ffmpeg_path = ffmpeg_path
        self.first_chunk_timeout_seconds = first_chunk_timeout_seconds
        self.max_seconds = max_seconds

    def _args(self, url: str, headers: dict[str, str], output: str,
              fragmented: bool) -> list[str]:
        proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
        args = build_ffmpeg_args(
            url,
            headers,
            output,
            no_check_certificates=self.no_check_certificates,
            proxy=proxy or None,
            fragmented=fragmented,
            max_seconds=self.max_seconds if fragmented else 0.0,
        )
        args[0] = self.ffmpeg_path
        return args

    def _require_ffmpeg(self) -> None:
        if shutil.which(self.ffmpeg_path) is None and not Path(
            self.ffmpeg_path
        ).exists():
            raise HlsStreamError(
                "ffmpeg is not installed; it is required for HLS streaming"
            )

    @asynccontextmanager
    async def open(
        self, url: str, headers: dict[str, str]
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        """Start ffmpeg and yield its stdout as an async byte iterator.

        The first chunk is read before yielding, so a missing binary
        or an immediately-failing ffmpeg raises HlsStreamError while
        the caller can still turn it into a structured 502 instead of
        a truncated 200. Exiting the context (including client
        disconnect, which closes the response body generator) kills
        the process.
        """
        self._require_ffmpeg()
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._args(url, headers, "pipe:1", fragmented=True),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            logger.warning("failed to start ffmpeg: %s", exc)
            raise HlsStreamError("failed to start ffmpeg") from exc
        assert proc.stdout is not None and proc.stderr is not None

        # Drain stderr continuously, keeping only the last lines for
        # the server log. An undrained pipe fills at ~64 KB of
        # segment errors and blocks ffmpeg mid-stream.
        stderr_tail: deque[str] = deque(maxlen=20)

        async def drain_stderr() -> None:
            assert proc.stderr is not None
            async for line in proc.stderr:
                stderr_tail.append(line.decode(errors="replace").rstrip())

        drain_task = asyncio.ensure_future(drain_stderr())
        try:
            try:
                first = await asyncio.wait_for(
                    proc.stdout.read(64 * 1024),
                    timeout=self.first_chunk_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise HlsStreamError(
                    "ffmpeg produced no output in time"
                ) from exc
            if not first:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
                if not drain_task.done():
                    try:
                        await asyncio.wait_for(
                            asyncio.shield(drain_task), timeout=5
                        )
                    except asyncio.TimeoutError:
                        pass
                logger.warning(
                    "ffmpeg failed to read HLS stream: %s",
                    stderr_tail[-1] if stderr_tail else "no stderr",
                )
                raise HlsStreamError("ffmpeg failed to read the HLS stream")

            async def body() -> AsyncIterator[bytes]:
                yield first
                while chunk := await proc.stdout.read(64 * 1024):
                    yield chunk

            yield body()
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            drain_task.cancel()
            try:
                await drain_task
            except (asyncio.CancelledError, Exception):
                pass

    async def download(
        self, url: str, headers: dict[str, str], path: Path
    ) -> Path:
        """Remux the HLS playlist straight to ``path`` (CLI fallback)."""
        self._require_ffmpeg()
        args = self._args(url, headers, str(path), fragmented=False)
        args.insert(1, "-y")  # overwrite a partial progressive attempt
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            logger.warning("failed to start ffmpeg: %s", exc)
            raise HlsStreamError("failed to start ffmpeg") from exc
        try:
            _, stderr = await proc.communicate()
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise
        if proc.returncode != 0 or not path.exists() or path.stat().st_size == 0:
            detail = stderr.decode(errors="replace").strip().splitlines()
            logger.warning(
                "ffmpeg HLS download failed: %s",
                detail[-1] if detail else "no stderr",
            )
            raise HlsStreamError("ffmpeg failed to download the HLS stream")
        return path
