# Deployment

Running the API with Docker, the production checklist, TLS/proxy
notes, and scaling guidance. All knobs referenced here are defined
in [Configuration](configuration.md).

## Docker

```bash
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

- The image installs `ffmpeg` (needed for the
  [HLS fallback](how-it-works.md#hls-fallback)) and runs as a
  non-root user with a healthcheck.
- Compose forwards every configuration variable from `.env` and
  runs the container read-only with all capabilities dropped and
  `no-new-privileges`.
- The API listens on `PORT` (default `8000`).

Without Docker, any host with Python 3.11+ and `ffmpeg` works —
see [Getting started](getting-started.md#run-locally).

## Production checklist

- [ ] **Set `API_KEY`.** With it empty and a non-loopback bind,
      anyone who can reach the server can use it as a download
      proxy. The server logs a warning in that configuration.
- [ ] **Bind deliberately.** `HOST=0.0.0.0` (default) listens on
      all interfaces; use `HOST=127.0.0.1` behind a reverse proxy.
- [ ] **Terminate TLS at a reverse proxy** (nginx, Caddy, …) and
      keep the API itself on loopback or a private network.
- [ ] **Remember `X-Forwarded-For` is ignored.** Behind a proxy,
      unauthenticated clients share the proxy's rate-limit bucket —
      another reason to require `API_KEY` there.
- [ ] **Size the stream caps** for your egress budget:
      `MAX_CONCURRENT_STREAMS`,
      `MAX_CONCURRENT_STREAMS_PER_IDENTITY`, and optionally
      `MAX_STREAM_BYTES` / `MAX_STREAM_SECONDS`.
- [ ] **Leave `ENABLE_DOCS=false`** unless you want FastAPI's
      interactive docs exposed unauthenticated.
- [ ] **Leave `NO_CHECK_CERTIFICATES=false`** unless you are behind
      a TLS-intercepting proxy (below).
- [ ] **Monitor `/health`** — it returns
      `{"status":"ok","version":"0.1.0"}` and reveals nothing else.

## TLS and proxies

- Normal deployments need no special settings: yt-dlp, the media
  proxy, and ffmpeg all verify TLS.
- Behind a **TLS-intercepting proxy** whose CA cannot be verified
  by the bundled trust stores, set `NO_CHECK_CERTIFICATES=true`.
  This skips TLS verification in yt-dlp, the media proxy, and
  ffmpeg's HLS playlist fetch. It is a deliberate, opt-in tradeoff
  — prefer installing the proxy CA properly where you can.
- If extraction and media fetch leave through **different egress
  IPs**, expect the CDN to reject progressive URLs (HTTP 474); the
  [HLS fallback](how-it-works.md#hls-fallback) covers this
  automatically, at the cost of `Range` support on those streams.

## Scaling notes

- **Extraction is the bottleneck**, not byte piping: each resolve
  runs yt-dlp. The bounded cache, in-flight dedup, and negative
  caching keep repeat/bad requests cheap; tune
  `CACHE_TTL_SECONDS` / `CACHE_MAX_ENTRIES` and
  `EXTRACTOR_MAX_CONCURRENCY` for your load.
- **Streams are bandwidth.** Concurrent-stream caps bound ffmpeg
  processes and sockets; per-stream byte/duration caps bound a
  single client's egress. Raise them only with the bandwidth to
  match.
- **State is in-process** (cache, rate limiter, stream caps), so
  run a single instance per public endpoint, or accept that limits
  apply per instance behind a load balancer.
- **Timeouts:** `EXTRACT_TIMEOUT_SECONDS` bounds yt-dlp's socket
  timeout (extraction is abandoned after that + 15s; the thread
  finishes in the background), and `UPSTREAM_TIMEOUT_SECONDS`
  bounds media connect/idle-read and ffmpeg's first chunk.

← Back to the [docs index](README.md)
