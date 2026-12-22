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
| **Extractor** | [yt-dlp](https://github.com/yt-dlp/yt-dlp) under the hood, wrapped so it can be mocked in tests |
| **Byte pipe** | `/api/stream` proxies media bytes with `Range` support for seeking and resumable downloads |
| **HLS fallback** | If the CDN rejects the progressive URL (they are IP-bound; observed as HTTP 474), `/api/stream` and CLI downloads remux the matching HLS playlist through ffmpeg instead |
| **Browser UI** | Paste a URL at `/`, pick a quality, stream or download |
| **Safety** | Only `pornhub.com` video pages accepted; the proxy only fetches media URLs the extractor returned from PornHub's CDN |
| **Auth and limits** | Optional API keys (`API_KEY`) with per-key / per-IP rate limiting |
| **Cache** | Resolved links cached for `CACHE_TTL_SECONDS` |
| **CLI** | `serve`, `resolve`, and `download` commands |
| **Deploy** | Docker and docker compose included |
| **Tests** | pytest suite with a mocked extractor, no live network, run in CI |

# Quickstart

## Local

You need Python 3.11+ and `ffmpeg` on your PATH (used for the HLS
fallback; the Docker image installs it for you).

```bash
git clone <your-fork-url> unofficial-pornhub-api
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m app.cli serve
```

Then open <http://localhost:8000/> or call the API:

```bash
curl "http://localhost:8000/health"
```

## Docker

```bash
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

# API reference

All errors use one shape:

```json
{"error": {"code": "invalid_url", "message": "only pornhub.com / pornhub.org video page URLs are accepted"}}
```

| Status | Code | Meaning |
|---|---|---|
| 400 | `invalid_url` | Not a `pornhub.com` video page URL |
| 401 | `unauthorized` | Missing or wrong `X-API-Key` (when `API_KEY` is set) |
| 404 | `video_unavailable` / `format_not_found` | Private/removed video, or unknown quality |
| 429 | `rate_limited` | Too many requests; see the `Retry-After` header |
| 502 | `extractor_failed` / `upstream_failed` | yt-dlp or the media host failed |

## `GET /health`

```bash
curl http://localhost:8000/health
# {"status":"ok","version":"0.1.0","auth":false}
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
`http_headers` the CDN expects with its URL (send them if you fetch
the link yourself); the `Cookie` header is stripped from this
response, though the stream proxy still sends it upstream. Formats
come in progressive (`https`, mp4) and HLS (`m3u8_native`) variants
per quality.

## `GET /api/stream?url=...&quality=720`

Pipes the media bytes through this server with `Range` support, so
players can seek and download managers can resume. Parameters:

- `url` (required): the video page URL
- `quality`: e.g. `360`, `720`, `1080` (best at or below that height)
- `format_id`: exact format from `/api/resolve` (wins over `quality`)
- `download=1`: send `Content-Disposition: attachment`

```bash
# Stream / play
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4

# Resumable download
curl -C - "http://localhost:8000/api/stream?url=<page-url>&quality=1080&download=1" -o video.mp4
```

The proxy never fetches arbitrary URLs: it only fetches the media URL
the extractor returned for a validated `pornhub.com` / `pornhub.org` page, and only
from PornHub CDN hosts over HTTPS.

### HLS fallback

Progressive mp4 URLs are signed for the IP that resolved them. If
this server fetches from a different egress (for example behind a
proxy), the CDN rejects the fetch — observed live as HTTP 474 — even
with the exact headers yt-dlp supplied. The HLS playlist for the same
quality is not IP-bound, so when the progressive fetch is rejected
and an HLS format exists at that quality, `/api/stream` pipes the
playlist through `ffmpeg -c copy` and serves fragmented MP4 instead.
Requesting an HLS `format_id` explicitly uses that path directly.

Caveat: `Range` is ignored on the ffmpeg path. The response is
always `200` with no `Content-Length` (`Accept-Ranges: none`),
because ffmpeg remuxes from the start and there is no byte offset to
seek to. Seeking and resumable downloads need the progressive path.
If ffmpeg is not installed or fails to start, the endpoint returns
the structured `502 upstream_failed` error.

# CLI

```bash
python -m app.cli resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
python -m app.cli download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
python -m app.cli serve --host 0.0.0.0 --port 8000
```

`download` uses the same fallback as `/api/stream`: if the
progressive URL is rejected and an HLS format exists at the chosen
quality, it downloads via ffmpeg instead.

# Configuration

| Variable | Default | Meaning |
|---|---|---|
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8000` | Bind port |
| `API_KEY` | _(empty)_ | Comma-separated API keys; empty disables auth |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-key (or per-IP) request limit |
| `CACHE_TTL_SECONDS` | `300` | Resolve cache lifetime; `0` disables |
| `EXTRACT_TIMEOUT_SECONDS` | `30` | yt-dlp socket timeout |
| `NO_CHECK_CERTIFICATES` | `false` | Skip TLS verification in yt-dlp, the media proxy, and ffmpeg's HLS playlist fetch (only for TLS-intercepting proxies whose CA cannot be verified) |
| `UPSTREAM_TIMEOUT_SECONDS` | `30` | Media proxy connect timeout |

When `API_KEY` is set, send it as the `X-API-Key` header (the browser
UI and `/api/stream` links also accept `?api_key=`).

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
