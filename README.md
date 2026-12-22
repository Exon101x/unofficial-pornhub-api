<h1 align="center">PornHub Downloader API</h1>
<p align="center"><em>A self-hosted API that resolves PornHub videos into stream and download links</em></p>

---

# Disclaimer

> [!IMPORTANT]
> This is an unofficial and unaffiliated project. The site serves adult
> material, so this is **adults only**. Only download content you have
> the rights to, respect the site's terms of service and your local
> law, and never use it for private or non-consensual content.
> No warranty is given.

---

# Features

| Category | Details |
|---|---|
| **Resolve** | A video page URL becomes metadata plus stream/download links per quality |
| **Extractor** | [yt-dlp](https://github.com/yt-dlp/yt-dlp) under the hood, wrapped so it can be mocked in tests; concurrency is bounded |
| **Byte pipe** | `/api/stream` proxies media bytes with `Range` support for seeking and resumable downloads |
| **HLS fallback** | If the CDN rejects the progressive URL (they are IP-bound; observed as HTTP 474), `/api/stream` and CLI downloads remux the matching HLS playlist through ffmpeg instead |
| **Browser UI** | Paste a URL at `/`, pick a quality, stream or download |
| **Safety** | Only `pornhub.com` / `pornhub.org` video pages accepted; the proxy only fetches extractor-returned media URLs from PornHub's CDN over HTTPS, re-validating every redirect hop; ffmpeg is restricted to https/tls/tcp/crypto protocols |
| **Auth and limits** | Optional API keys (`API_KEY`) with per-key / per-IP rate limiting, failed-auth throttling, and concurrent-stream caps |
| **Cache** | Bounded resolve cache (`CACHE_TTL_SECONDS`, `CACHE_MAX_ENTRIES`) with in-flight dedup and brief negative caching |
| **CLI** | `serve`, `resolve`, and `download` commands (downloads are atomic via a `.part` file) |
| **Deploy** | Docker and docker compose included |
| **Tests** | pytest suite with a mocked extractor, no live network, run in CI |

# Quickstart

## Local

You need Python 3.11+ and `ffmpeg` on your PATH (used for the HLS
fallback; the Docker image installs it for you).

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m app.cli serve
```

`.env` in the working directory is loaded at startup; real
environment variables take precedence over it.

Then open <http://localhost:8000/> or call the API:

```bash
curl "http://localhost:8000/health"
```

## Docker

```bash
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

Compose forwards every configuration variable below and runs the
container read-only with all capabilities dropped.

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can reach
> the server can use it as a download proxy. The server logs a
> warning in that configuration; set `API_KEY` before exposing it.

# API reference

All errors use one shape. Error messages are generic; detail (which
can contain signed URLs) is logged server-side only.

```json
{"error": {"code": "invalid_url", "message": "only pornhub.com / pornhub.org video page URLs are accepted"}}
```

| Status | Code | Meaning |
|---|---|---|
| 400 | `invalid_url` | Not a `pornhub.com` / `pornhub.org` video page URL |
| 400 | `invalid_quality` | Quality is not a height (`720`/`720p`) or a known quality label |
| 401 | `unauthorized` | Missing or wrong `X-API-Key` (when `API_KEY` is set) |
| 404 | `video_unavailable` / `format_not_found` | Private/removed video, or unknown `format_id` |
| 416 | `range_not_satisfiable` | Requested `Range` cannot be satisfied (passed through from the CDN) |
| 429 | `rate_limited` / `too_many_streams` | Too many requests, failed auth attempts, or concurrent streams; see the `Retry-After` header |
| 502 | `extractor_failed` / `upstream_failed` | yt-dlp or the media host failed |

There is no CORS middleware: cross-origin browser clients cannot call
the API. The bundled UI is same-origin. FastAPI's interactive docs
(`/docs`, `/redoc`, `/openapi.json`) are disabled unless
`ENABLE_DOCS=true`, since they would otherwise be exposed
unauthenticated.

## `GET /health`

```bash
curl http://localhost:8000/health
# {"status":"ok","version":"0.1.0"}
```

## `GET /api/resolve?url=...` and `POST /api/resolve`

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

curl -X POST http://localhost:8000/api/resolve \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: your-key' \
  -d '{"url": "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"}'
```

Response (trimmed):

```json
{
  "id": "phXXXXXXXXX",
  "title": "Example Video",
  "duration": 612,
  "thumbnail": "https://ei.phncdn.com/...",
  "uploader": "example",
  "view_count": 12345,
  "webpage_url": "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX",
  "formats": [
    {
      "format_id": "720",
      "quality": "720p",
      "height": 720,
      "width": 1280,
      "ext": "mp4",
      "protocol": "https",
      "filesize": 104857600,
      "tbr": 2000,
      "url": "https://ev.phncdn.com/...",
      "http_headers": {"User-Agent": "...", "Referer": "https://www.pornhub.com/..."}
    },
    {
      "format_id": "720-hls",
      "quality": "720p",
      "protocol": "m3u8_native",
      "url": "https://hv-h.phncdn.com/.../playlist.m3u8",
      "http_headers": {"User-Agent": "...", "Referer": "https://www.pornhub.com/..."}
    }
  ]
}
```

Direct `url` links are signed and expire; resolve again when one stops
working, or use the stream proxy below. Each format carries the
allowlisted `http_headers` the CDN expects with its URL (send them if
you fetch the link yourself); credential headers such as `Cookie`
and `Authorization` are stripped from this response, though the
stream proxy still sends them upstream. Formats come in progressive
(`https`, mp4) and HLS (`m3u8_native`) variants per quality.

## `GET /api/stream?url=...&quality=720`

Pipes the media bytes through this server with `Range` support, so
players can seek and download managers can resume. Parameters:

- `url` (required): the video page URL
- `quality`: e.g. `360`, `720`, `1080` (best at or below that height;
  if every format is above it, the lowest available is used). An
  unknown quality label is a `400 invalid_quality`.
- `format_id`: exact format from `/api/resolve` (wins over `quality`;
  unknown ids are `404 format_not_found`)
- `download=1`: send `Content-Disposition: attachment`

```bash
# Stream / play
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4

# Resumable download
curl -C - "http://localhost:8000/api/stream?url=<page-url>&quality=1080&download=1" -o video.mp4
```

The proxy never fetches arbitrary URLs: it only fetches the media URL
the extractor returned for a validated `pornhub.com` / `pornhub.org`
page, only from PornHub CDN hosts over HTTPS, and it re-validates
every redirect hop the same way (credential headers are dropped when
a redirect crosses hosts). Concurrent streams are capped
(`MAX_CONCURRENT_STREAMS`, per identity too); excess requests get
`429 too_many_streams`. Optional per-stream byte/duration caps cut
streams off mid-flight when set. `HEAD /api/stream` is answered
cheaply (auth and rate limit only, no resolve or fetch).

### HLS fallback

Progressive mp4 URLs are signed for the IP that resolved them. If
this server fetches from a different egress (for example behind a
proxy), the CDN rejects the fetch — observed live as HTTP 474 — even
with the exact headers yt-dlp supplied. The HLS playlist for the same
quality is not IP-bound, so when the progressive fetch is rejected
with 474 or a 5xx (or fails at the network level) and an HLS format
exists at that quality, `/api/stream` pipes the playlist through
`ffmpeg -c copy` and serves fragmented MP4 instead. Requesting an
HLS `format_id` explicitly uses that path directly. Other upstream
statuses are not fallback triggers: `416` is passed through, and
`401`/`403` become `502 upstream_failed`.

Caveat: `Range` is ignored on the ffmpeg path. The response is
always `200` with no `Content-Length` (`Accept-Ranges: none`),
because ffmpeg remuxes from the start and there is no byte offset to
seek to. Seeking and resumable downloads need the progressive path.
If ffmpeg is not installed or fails to start, the endpoint returns
the structured `502 upstream_failed` error; a mid-stream ffmpeg
failure truncates the `200` response.

# CLI

```bash
python -m app.cli resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
python -m app.cli download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
python -m app.cli serve --host 0.0.0.0 --port 8000
```

`download` uses the same fallback as `/api/stream`: if the
progressive URL is rejected (474/5xx/network) and an HLS format
exists at the chosen quality, it downloads via ffmpeg instead. The
file is written to `<output>.part` and renamed into place only on
success, so failures never leave a truncated file or clobber an
existing one.

# Configuration

Configuration comes from the environment, with `.env` in the working
directory loaded first (real environment variables win). Invalid
values fail startup with an error naming the variable.

| Variable | Default | Meaning |
|---|---|---|
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8000` | Bind port |
| `API_KEY` | _(empty)_ | Comma-separated API keys; empty disables auth |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-key (or per-IP) request limit |
| `AUTH_FAILURE_LIMIT_PER_MINUTE` | `10` | Failed-auth attempts per IP before `429`s |
| `CACHE_TTL_SECONDS` | `300` | Resolve cache lifetime; `0` disables the positive cache |
| `CACHE_MAX_ENTRIES` | `512` | Resolve cache size cap (LRU eviction); `0` disables caching |
| `NEGATIVE_CACHE_TTL_SECONDS` | `60` | How long resolve failures are cached |
| `MAX_CONCURRENT_STREAMS` | `4` | Concurrent `/api/stream` responses, globally |
| `MAX_CONCURRENT_STREAMS_PER_IDENTITY` | `2` | Concurrent streams per API key / IP |
| `MAX_STREAM_SECONDS` | `0` | Per-stream duration cap in seconds; `0` disables |
| `MAX_STREAM_BYTES` | `0` | Per-stream byte cap; `0` disables |
| `EXTRACT_TIMEOUT_SECONDS` | `30` | yt-dlp socket timeout; overall extraction is abandoned after this + 15s (the thread finishes in the background) |
| `EXTRACTOR_MAX_CONCURRENCY` | `4` | Concurrent yt-dlp extractions |
| `UPSTREAM_TIMEOUT_SECONDS` | `30` | Media proxy connect/idle-read timeout; also ffmpeg's first-chunk timeout |
| `NO_CHECK_CERTIFICATES` | `false` | Skip TLS verification in yt-dlp, the media proxy, and ffmpeg's HLS playlist fetch (only for TLS-intercepting proxies whose CA cannot be verified) |
| `ENABLE_DOCS` | `false` | Expose `/docs`, `/redoc`, `/openapi.json` (unauthenticated) |

When `API_KEY` is set, send it as the `X-API-Key` header. Only
`/api/stream` also accepts `?api_key=...` (so `<video src>` links
work); the key is redacted from access logs. Rate-limit identity is a
hash of the key, or the client IP as seen by the server —
`X-Forwarded-For` is ignored, so behind a reverse proxy
unauthenticated clients share the proxy's IP bucket (use `API_KEY`
there). The browser UI keeps the key in `sessionStorage` only.

# Development

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Tests mock the extractor, the media fetcher, and the ffmpeg HLS
streamer, so they never touch the live site or need a real ffmpeg.

# Responsible use

Adults only. Only download content you own or have permission to
download, respect PornHub's terms of service and copyright law, and
follow the laws where you live. This project is not affiliated with
PornHub or Aylo.

## License

MIT, see [LICENSE](LICENSE).
