# How it works

Architecture, the progressive-vs-HLS story, `Range` behavior,
caching, and the security model. For usage see the
[API reference](api-reference.md); for knobs see
[Configuration](configuration.md).

## Architecture

```text
client ──► FastAPI app (app/main.py)
             ├─ validation   pornhub.com/.org video-page URLs only
             ├─ auth + rate limiting + stream caps
             ├─ resolve cache (bounded, dedup, negative caching)
             ├─ extractor    yt-dlp, bounded concurrency (app/extractor.py)
             ├─ media proxy  Range-aware byte pipe (app/media.py)
             └─ HLS streamer ffmpeg remux fallback (app/hls.py)
```

1. **Validate.** Only `pornhub.com` / `pornhub.org` video page URLs
   are accepted; everything else is a `400 invalid_url` before any
   network access.
2. **Resolve.** yt-dlp extracts metadata and formats (progressive
   MP4 and HLS variants per quality), wrapped behind a small
   interface so tests can mock it. Extraction concurrency is bounded
   (`EXTRACTOR_MAX_CONCURRENCY`).
3. **Serve.** `/api/resolve` returns metadata + signed links;
   `/api/stream` pipes the bytes through this server so players can
   seek and downloads can resume.

## Progressive vs HLS

Each quality typically comes in two variants:

| Variant | Protocol | Shape |
|---|---|---|
| Progressive | `https` | One MP4 file on the CDN; supports byte `Range` |
| HLS | `m3u8_native` | Playlist + segments; not IP-bound |

The progressive URL is preferred: it's a plain file, so `Range`
seeking and resumable downloads work exactly.

## HLS fallback

Progressive MP4 URLs are signed for the IP that resolved them. If
this server fetches from a different egress (for example behind a
proxy), the CDN rejects the fetch — observed live as HTTP 474 — even
with the exact headers yt-dlp supplied. The HLS playlist for the
same quality is not IP-bound, so when the progressive fetch is
rejected with 474 or a 5xx (or fails at the network level) and an
HLS format exists at that quality, `/api/stream` pipes the playlist
through `ffmpeg -c copy` and serves fragmented MP4 instead.
Requesting an HLS `format_id` explicitly uses that path directly.
CLI downloads fall back the same way.

Other upstream statuses are **not** fallback triggers: `416` is
passed through, and `401`/`403` become `502 upstream_failed`.

Caveats:

- `Range` is ignored on the ffmpeg path. The response is always
  `200` with no `Content-Length` (`Accept-Ranges: none`), because
  ffmpeg remuxes from the start and there is no byte offset to seek
  to. Seeking and resumable downloads need the progressive path.
- If ffmpeg is not installed or fails to start, the endpoint
  returns the structured `502 upstream_failed` error; a mid-stream
  ffmpeg failure truncates the `200` response.
- ffmpeg is restricted to `https`/`tls`/`tcp`/`crypto` protocols,
  so a hostile playlist cannot make it fetch local files or other
  schemes.

## Range behavior

- On the progressive path, the client's `Range` header is forwarded
  to the CDN and the `206`/`Content-Range` response is passed back,
  so seeking and `curl -C -` resume work.
- An unsatisfiable range returns `416 range_not_satisfiable`,
  passed through from the CDN (it does not trigger the HLS
  fallback).
- On the HLS fallback path, `Range` is ignored (see above).
- `HEAD /api/stream` is answered cheaply — auth and rate limit
  only, no resolve or fetch.

## Caching

- Successful resolves are cached for `CACHE_TTL_SECONDS`
  (default `300`), in a bounded LRU cache
  (`CACHE_MAX_ENTRIES`, default `512`).
- Concurrent resolves of the same URL share one in-flight
  extraction instead of stampeding yt-dlp.
- Failures are negative-cached briefly
  (`NEGATIVE_CACHE_TTL_SECONDS`, default `60`), so repeated bad
  viewkeys don't each cost a full extraction.
- Signed media URLs expire; when a cached link stops working,
  resolve again after the TTL or lower `CACHE_TTL_SECONDS`.

## Security model

The proxy is designed not to become an open relay:

- **Page validation.** Only `pornhub.com` / `pornhub.org` video
  pages are resolved; lookalike hosts and URLs with embedded
  credentials are rejected.
- **Media validation.** The proxy only fetches media URLs the
  extractor returned, only from PornHub CDN hosts over HTTPS.
  Media URLs with userinfo or non-443 ports are rejected.
- **Redirect re-validation.** Redirects are followed manually
  (≤3 hops) and every hop is re-validated the same way; credential
  headers are dropped when a redirect crosses hosts.
- **Header handling.** Resolve responses carry only allowlisted
  `http_headers`; credential headers (`Cookie`, `Authorization`,
  …) are stripped from responses and never passed to ffmpeg.
  CR/LF/control characters are stripped from header values.
- **Auth and limits.** Optional API keys with constant-time
  comparison, failed-auth throttling, per-identity rate limits,
  and concurrent-stream caps. See
  [Configuration](configuration.md#auth-and-api-keys).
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
TLS-intercepting proxies whose CA cannot be verified. It is opt-in
and defaults off — see [Deployment](deployment.md#tls-and-proxies).

← Back to the [docs index](README.md)
