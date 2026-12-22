# Configuration

All configuration comes from environment variables, with `.env` in
the working directory loaded first (real environment variables win).
Invalid values fail startup with an error naming the variable.
Start from the template:

```bash
cp .env.example .env
```

## Environment variables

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

## `.env` usage

- `.env` is read from the **working directory** at startup.
- Real environment variables take precedence over `.env` values.
- Docker Compose forwards every variable above into the container,
  so the same `.env` works for both local and Docker runs.

## Auth and API keys

- Set `API_KEY` to one key, or several comma-separated keys
  (`API_KEY=key-one,key-two`). Empty means auth is disabled.
- Clients send the key as the `X-API-Key` header:

  ```bash
  curl -H 'X-API-Key: your-key' "http://localhost:8000/api/resolve?url=<page-url>"
  ```

- Only `/api/stream` also accepts `?api_key=...`, so `<video src>`
  links work; the key is redacted from access logs.
- The browser UI keeps the key in `sessionStorage` only — it is
  never persisted to `localStorage`.
- Failed auth attempts are throttled per IP
  (`AUTH_FAILURE_LIMIT_PER_MINUTE`), so online key guessing gets
  `429`s.

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can reach
> the server can use it as a download proxy. The server logs a
> warning in that configuration; set `API_KEY` before exposing it.

## Rate limits

- `RATE_LIMIT_PER_MINUTE` (default `30`) applies per identity: a
  hash of the API key when auth is used, otherwise the client IP as
  seen by the server.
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

Excess concurrent streams get `429 too_many_streams`. Caps cut
streams off mid-flight when set — size them with your egress budget
in mind (see [Deployment](deployment.md#scaling-notes)).

## Cache

Resolves are cached so repeat requests don't re-run yt-dlp:
`CACHE_TTL_SECONDS` (default `300`), bounded by `CACHE_MAX_ENTRIES`
(default `512`, LRU eviction), with in-flight dedup and brief
negative caching of failures (`NEGATIVE_CACHE_TTL_SECONDS`, default
`60`). Background: [How it works](how-it-works.md#caching).

← Back to the [docs index](README.md)
