# API reference

Endpoints, parameters, examples, error codes, authentication,
rate limits, stream caps, caching, every environment variable, and
how the service works under the hood. To run it see
[DEPLOY.md](DEPLOY.md); to call it from your own app see
[EMBED.md](EMBED.md); for the command line see [CLI.md](CLI.md).

## Endpoints at a glance

| Method & path | Purpose |
|---|---|
| `GET /` | Browser UI: paste a URL, pick a quality, stream or download |
| `GET /health` | Liveness + version |
| `GET /api/resolve?url=...` | Resolve a video page to metadata + format links |
| `POST /api/resolve` | Same, with a JSON body |
| `GET /api/stream?url=...` | Pipe media bytes with `Range` support |
| `HEAD /api/stream` | Cheap probe (auth + rate limit only, no resolve/fetch) |

Only `pornhub.com` / `pornhub.org` video page URLs are accepted.

There is no CORS middleware: cross-origin browser clients cannot
call the API. The bundled UI is same-origin. FastAPI's interactive
docs (`/docs`, `/redoc`, `/openapi.json`) are disabled unless
`ENABLE_DOCS=true`, since they would otherwise be exposed
unauthenticated.

## Errors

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

Common causes and fixes: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## `GET /health`

```bash
curl http://localhost:8000/health
# {"status":"ok","version":"0.1.0"}
```

`/health` is unauthenticated and reveals nothing else, so it is
safe to point a monitor or load balancer at.

## `GET /api/resolve?url=...` and `POST /api/resolve`

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

curl -X POST http://localhost:8000/api/resolve \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: your-api-key' \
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

Notes:

- Direct `url` links are signed and expire; resolve again when one
  stops working, or use the stream proxy below.
- Each format carries the allowlisted `http_headers` the CDN
  expects with its URL — send them if you fetch the link yourself.
  Credential headers such as `Cookie` and `Authorization` are
  stripped from this response, though the stream proxy still sends
  them upstream.
- Formats come in progressive (`https`, mp4) and HLS
  (`m3u8_native`) variants per quality. Why both exist:
  [Progressive vs HLS](#progressive-vs-hls).

## `GET /api/stream?url=...&quality=720`

Pipes the media bytes through this server with `Range` support, so
players can seek and download managers can resume.

| Parameter | Required | Meaning |
|---|---|---|
| `url` | yes | The video page URL |
| `quality` | no | e.g. `360`, `720`, `1080` — best at or below that height; if every format is above it, the lowest available is used. An unknown quality label is a `400 invalid_quality`. Omit it for the best progressive format |
| `format_id` | no | Exact format from `/api/resolve` (wins over `quality`; unknown ids are `404 format_not_found`) |
| `download=1` | no | Send `Content-Disposition: attachment` |
| `api_key` | no | Only accepted on this endpoint, so `<video src>` links work (see [Auth and API keys](#auth-and-api-keys)) |

```bash
# Stream / play
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4

# Resumable download
curl -C - "http://localhost:8000/api/stream?url=<page-url>&quality=1080&download=1" -o video.mp4
```

Behaviour worth knowing:

- The proxy never fetches arbitrary URLs — only the media URL the
  extractor returned for a validated page, only from PornHub CDN
  hosts over HTTPS, re-validating every redirect hop. Details:
  [Security model](#security-model).
- Concurrent streams are capped (`MAX_CONCURRENT_STREAMS`, per
  identity too); excess requests get `429 too_many_streams`.
  Optional per-stream byte/duration caps cut streams off
  mid-flight when set.
- `HEAD /api/stream` is answered cheaply (auth and rate limit
  only, no resolve or fetch).
- If the CDN rejects the progressive URL, the matching HLS
  playlist is remuxed through ffmpeg instead — on that path
  `Range` is ignored and the response is always `200`. See
  [HLS fallback](#hls-fallback).

## Auth and API keys

- Set `API_KEY` to one key, or several comma-separated keys
  (`API_KEY=key-one,key-two`). Empty means auth is disabled.
- Clients send the key as the `X-API-Key` header:

  ```bash
  curl -H 'X-API-Key: your-api-key' \
    "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
  ```

- Only `/api/stream` also accepts `?api_key=your-api-key` so
  `<video src>` links work; the key is redacted from access logs.
  Everywhere else the header is required, so keys stay out of
  URLs and logs.
- The browser UI keeps the key in `sessionStorage` only — it is
  never persisted to `localStorage`.
- Failed auth attempts are throttled per IP
  (`AUTH_FAILURE_LIMIT_PER_MINUTE`), so online key guessing gets
  `429`s. Keys are compared in constant time.

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can
> reach the server can use it as a download proxy. The server logs
> a warning in that configuration; set `API_KEY` before exposing
> it. See [CAUTION.md](CAUTION.md).

## Rate limits

- `RATE_LIMIT_PER_MINUTE` (default `30`) applies per identity: a
  hash of the API key when auth is used, otherwise the client IP
  as seen by the server.
- `X-Forwarded-For` is ignored, so behind a reverse proxy
  unauthenticated clients share the proxy's IP bucket — use
  `API_KEY` there.
- Excess requests get `429 rate_limited` with a `Retry-After`
  header.

## Stream caps

Bandwidth is bounded separately from request rate:

| Knob | Default | Effect |
|---|---|---|
| `MAX_CONCURRENT_STREAMS` | `4` | Global concurrent `/api/stream` responses |
| `MAX_CONCURRENT_STREAMS_PER_IDENTITY` | `2` | Concurrent streams per API key / IP |
| `MAX_STREAM_SECONDS` | `0` (off) | Cut a stream off after this many seconds |
| `MAX_STREAM_BYTES` | `0` (off) | Cut a stream off after this many bytes |

Excess concurrent streams are rejected immediately (not queued)
with `429 too_many_streams`. Caps cut streams off mid-flight when
set — size them with your egress budget in mind (see
[DEPLOY.md](DEPLOY.md#scaling-notes)).

## Cache

Resolves are cached so repeat requests don't re-run yt-dlp:
`CACHE_TTL_SECONDS` (default `300`), bounded by
`CACHE_MAX_ENTRIES` (default `512`, LRU eviction), with in-flight
dedup and brief negative caching of failures
(`NEGATIVE_CACHE_TTL_SECONDS`, default `60`). Background:
[Caching](#caching).

## Environment variables

All configuration comes from environment variables, with `.env` in
the working directory loaded first (real environment variables
win). Invalid values fail startup with an error naming the
variable. Start from the template:

```bash
cp .env.example .env
```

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

`.env` usage:

- `.env` is read from the **working directory** at startup, so
  start the server from the directory that contains it (or set
  real environment variables instead).
- Real environment variables take precedence over `.env` values.
- Docker Compose forwards every variable above into the
  container, so the same `.env` works for both local and Docker
  runs.
- Settings are read once at startup; restart the server after
  changing them.

## How it works

```text
client ──► FastAPI app (pornhubdl/main.py)
             ├─ validation   pornhub.com/.org video-page URLs only
             ├─ auth + rate limiting + stream caps
             ├─ resolve cache (bounded, dedup, negative caching)
             ├─ extractor    yt-dlp, bounded concurrency (pornhubdl/extractor.py)
             ├─ media proxy  Range-aware byte pipe (pornhubdl/media.py)
             └─ HLS streamer ffmpeg remux fallback (pornhubdl/hls.py)
```

1. **Validate.** Only `pornhub.com` / `pornhub.org` video page
   URLs are accepted; everything else is a `400 invalid_url`
   before any network access.
2. **Resolve.** yt-dlp extracts metadata and formats (progressive
   MP4 and HLS variants per quality), wrapped behind a small
   interface so tests can mock it. Extraction concurrency is
   bounded (`EXTRACTOR_MAX_CONCURRENCY`).
3. **Serve.** `/api/resolve` returns metadata + signed links;
   `/api/stream` pipes the bytes through this server so players
   can seek and downloads can resume.

### Progressive vs HLS

Each quality typically comes in two variants:

| Variant | Protocol | Shape |
|---|---|---|
| Progressive | `https` | One MP4 file on the CDN; supports byte `Range` |
| HLS | `m3u8_native` | Playlist + segments; not IP-bound |

The progressive URL is preferred: it's a plain file, so `Range`
seeking and resumable downloads work exactly.

### HLS fallback

Progressive MP4 URLs are signed for the IP that resolved them. If
this server fetches from a different egress (for example behind a
proxy), the CDN rejects the fetch — observed live as HTTP 474 —
even with the exact headers yt-dlp supplied. The HLS playlist for
the same quality is not IP-bound, so when the progressive fetch is
rejected with 474 or a 5xx (or fails at the network level) and an
HLS format exists at that quality, `/api/stream` pipes the
playlist through `ffmpeg -c copy` and serves fragmented MP4
instead. Requesting an HLS `format_id` explicitly uses that path
directly. CLI downloads fall back the same way (see
[CLI.md](CLI.md)).

Other upstream statuses are **not** fallback triggers: `416` is
passed through, and `401`/`403` become `502 upstream_failed`.

Caveats:

- `Range` is ignored on the ffmpeg path. The response is always
  `200` with no `Content-Length` (`Accept-Ranges: none`), because
  ffmpeg remuxes from the start and there is no byte offset to
  seek to. Seeking and resumable downloads need the progressive
  path.
- If ffmpeg is not installed or fails to start, the endpoint
  returns the structured `502 upstream_failed` error; a
  mid-stream ffmpeg failure truncates the `200` response.
- ffmpeg is restricted to `https`/`tls`/`tcp`/`crypto`
  protocols, so a hostile playlist cannot make it fetch local
  files or other schemes.

### Range behaviour

- On the progressive path, the client's `Range` header is
  forwarded to the CDN and the `206`/`Content-Range` response is
  passed back, so seeking and `curl -C -` resume work.
- An unsatisfiable range returns `416 range_not_satisfiable`,
  passed through from the CDN (it does not trigger the HLS
  fallback).
- On the HLS fallback path, `Range` is ignored (see above).
- `HEAD /api/stream` is answered cheaply — auth and rate limit
  only, no resolve or fetch.

### Caching

- Successful resolves are cached for `CACHE_TTL_SECONDS`
  (default `300`), in a bounded LRU cache (`CACHE_MAX_ENTRIES`,
  default `512`).
- Concurrent resolves of the same URL share one in-flight
  extraction instead of stampeding yt-dlp.
- Failures are negative-cached briefly
  (`NEGATIVE_CACHE_TTL_SECONDS`, default `60`), so repeated bad
  viewkeys don't each cost a full extraction.
- Signed media URLs expire; when a cached link stops working,
  resolve again after the TTL or lower `CACHE_TTL_SECONDS`.

### Security model

The proxy is designed not to become an open relay:

- **Page validation.** Only `pornhub.com` / `pornhub.org` video
  pages are resolved; lookalike hosts and URLs with embedded
  credentials are rejected.
- **Media validation.** The proxy only fetches media URLs the
  extractor returned, only from PornHub CDN hosts over HTTPS.
  Media URLs with userinfo or non-443 ports are rejected.
- **Redirect re-validation.** Redirects are followed manually
  (≤3 hops) and every hop is re-validated the same way;
  credential headers are dropped when a redirect crosses hosts.
- **Header handling.** Resolve responses carry only allowlisted
  `http_headers`; credential headers (`Cookie`, `Authorization`,
  …) are stripped from responses and never passed to ffmpeg.
  CR/LF/control characters are stripped from header values.
- **Auth and limits.** Optional API keys with constant-time
  comparison, failed-auth throttling, per-identity rate limits,
  and concurrent-stream caps. See
  [Auth and API keys](#auth-and-api-keys).
- **Error hygiene.** Client-facing error messages are generic;
  detail that can contain signed URLs is logged server-side only.
- **UI safety.** The browser UI renders metadata with
  `textContent` (no `innerHTML`), validates link URLs, keeps the
  API key in `sessionStorage`, and is served with a CSP.
- **No CORS, no docs by default.** Cross-origin browser clients
  cannot call the API, and FastAPI's `/docs` are disabled unless
  `ENABLE_DOCS=true`.

Known tradeoff: `NO_CHECK_CERTIFICATES=true` disables TLS
verification (yt-dlp, media proxy, ffmpeg playlist fetch) for
TLS-intercepting proxies whose CA cannot be verified. It is
opt-in and defaults off — see
[DEPLOY.md](DEPLOY.md#tls-and-proxies) and
[CAUTION.md](CAUTION.md).

← Back to the [docs index](README.md)
