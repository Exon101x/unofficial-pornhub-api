# Troubleshooting

Common failures, what they mean, and how to fix them. Error codes
and configuration knobs referenced here are defined in
[API.md](API.md); deployment context is in [DEPLOY.md](DEPLOY.md).

## Stream ignores `Range` / seeking doesn't work / no `Content-Length`

You are on the **HLS fallback** path, and that is expected
behaviour there. Progressive MP4 URLs are signed for the IP that
resolved them; when this server fetches from a different egress,
the CDN rejects the fetch — observed live as HTTP 474 — so
`/api/stream` remuxes the matching HLS playlist through
`ffmpeg -c copy` instead. ffmpeg remuxes from the start, so there
is no byte offset to seek to: `Range` is ignored, the response is
always `200`, and there is no `Content-Length`
(`Accept-Ranges: none`).

- Playback and full downloads still work; seeking and resumable
  downloads need the progressive path.
- To get the progressive path back, make extraction and media
  fetch leave through the same egress IP (check proxy settings
  for yt-dlp vs the server process).
- Requesting an HLS `format_id` explicitly always uses this path.
- Details: [HLS fallback](API.md#hls-fallback).

## `502 upstream_failed` when streaming or downloading

The media host or ffmpeg failed. Common causes:

- **ffmpeg is missing.** The HLS fallback (and any explicit HLS
  `format_id`) needs `ffmpeg` on your `PATH`. Install it, or use
  the Docker image, which includes it. If ffmpeg is not installed
  or fails to start, `/api/stream` returns `502 upstream_failed`;
  a mid-stream ffmpeg failure truncates the `200` response.
- **The CDN returned 401/403.** Those are not fallback triggers
  (only 474, 5xx, and network failures are) and surface as
  `502 upstream_failed`.
- **No HLS format exists** at the chosen quality to fall back to.
- **A signed link expired.** Direct format URLs from
  `/api/resolve` expire; resolve again, or use `/api/stream`.

Check the server log for detail — client-facing messages are
deliberately generic because detail can contain signed URLs.

## TLS / certificate errors behind a proxy

If yt-dlp, the media proxy, or ffmpeg fail TLS verification
behind a TLS-intercepting proxy whose CA cannot be verified by
the bundled trust stores, set:

```bash
NO_CHECK_CERTIFICATES=true
```

This skips TLS verification in all three places. It is a
deliberate, opt-in tradeoff — prefer installing the proxy CA
properly where you can, and never enable it just to make an error
go away on a normal network. See
[CAUTION.md](CAUTION.md#no_check_certificates) and
[DEPLOY.md](DEPLOY.md#tls-and-proxies).

Note the related symptom: if extraction and media fetch leave
through different egress IPs, expect HTTP 474 on progressive URLs
and automatic HLS fallback (above), not a TLS error.

## `401 unauthorized`

`API_KEY` is set on the server and the request's key is missing
or wrong.

- Send the key as the **`X-API-Key` header**:
  `curl -H 'X-API-Key: your-api-key' ...`
- `?api_key=` is accepted **only on `/api/stream`** (for
  `<video src>` links). Using it on `/api/resolve` still returns
  `401`.
- With several comma-separated keys in `API_KEY`, any one of them
  works; check for stray whitespace or a stale `.env` value (see
  [`.env` pitfalls](#env-not-loaded--settings-not-taking-effect)).
- In the browser UI, the key is kept in `sessionStorage` only, so
  a new tab/session starts empty — re-enter it.
- Repeated failures are throttled per IP
  (`AUTH_FAILURE_LIMIT_PER_MINUTE`, default `10`): after that,
  even the failure response becomes `429 rate_limited` until the
  window passes. See [API.md](API.md#auth-and-api-keys).

## `429 rate_limited` / `429 too_many_streams`

Two different limits, both with a `Retry-After` header:

- **`rate_limited`** — too many requests per minute for your
  identity (`RATE_LIMIT_PER_MINUTE`, default `30`; per API key,
  or per IP when auth is off), or too many failed auth attempts
  from your IP. Slow down, cache resolves client-side, or raise
  the limit. Behind a reverse proxy, `X-Forwarded-For` is
  ignored, so unauthenticated clients share the proxy's bucket —
  use `API_KEY` so identities are per-key.
- **`too_many_streams`** — too many concurrent `/api/stream`
  responses, globally (`MAX_CONCURRENT_STREAMS`, default `4`) or
  per identity (`MAX_CONCURRENT_STREAMS_PER_IDENTITY`, default
  `2`). Excess streams are rejected immediately, not queued;
  retry shortly or raise the caps (mind your egress budget).
  Long-lived streams hold their slot until they finish or hit
  `MAX_STREAM_SECONDS` / `MAX_STREAM_BYTES` when set.

## `404 video_unavailable` / `404 format_not_found`

- **`video_unavailable`** — the video is private, removed,
  members-only, age-restricted, or otherwise unavailable, or no
  playable formats were found. There is nothing to fix
  server-side; do not try to work around access controls (see
  [CAUTION.md](CAUTION.md)).
- **`format_not_found`** — the `format_id` you asked for is not
  in the resolve result. Re-resolve and pick an id from the
  current `formats` list; ids are not guaranteed stable.
- Failures are negative-cached for `NEGATIVE_CACHE_TTL_SECONDS`
  (default `60`), so an immediate retry of a just-failed URL may
  return the same `404`/`502` without a fresh extraction. Wait
  out the window (or lower the setting) before concluding a video
  is really gone.

## `400 invalid_quality` / `400 invalid_url`

- **`invalid_quality`** — `quality` must be a height (`720` or
  `720p`) or an exact quality label from `/api/resolve` (e.g.
  `720p`). Unknown labels are rejected rather than silently
  returning the best format. Omit `quality` for best progressive.
- **`invalid_url`** — only `pornhub.com` / `pornhub.org` video
  page URLs are accepted. Lookalike hosts, non-video pages, and
  URLs with embedded credentials are rejected before any network
  access. Check the URL is the full video page URL (with its
  `viewkey`), not a CDN/media link.

## `.env` not loaded / settings not taking effect

- `.env` is read from the **working directory** at startup. If
  you launch from elsewhere (systemd unit, `uvicorn` from another
  folder, a shortcut), the `.env` next to the code is not the one
  being read. Start from the directory containing `.env`, set
  the unit's working directory, or use real environment
  variables.
- **Real environment variables win** over `.env`. A stale exported
  `API_KEY`/`PORT` in your shell, compose file, or service unit
  silently overrides the file you just edited.
- Settings are read once at startup — **restart the server**
  after changing them.
- Invalid values fail startup with an error naming the variable;
  if the server won't start after an edit, read that message
  first.
- With Docker Compose, variables are forwarded from `.env` into
  the container; recreate the container (`docker compose up`)
  after changing them.
- The "API_KEY is not set and HOST is not loopback" warning at
  startup means auth really is off — your key did not reach the
  process. See [CAUTION.md](CAUTION.md).

## Port conflicts / address already in use

Something else is already listening on `PORT` (default `8000`),
or a previous instance is still running.

- Pick another port: `PORT=8001 pornhubdl serve`, or
  `pornhubdl serve --port 8001` (the flag overrides `PORT`).
- With Docker, change `PORT` in `.env` — compose publishes the
  same host/container port — and recreate the container.
- Behind nginx/systemd, make sure the unit's `PORT`, the nginx
  upstream, and any healthcheck all agree.

## `/docs` returns 404

FastAPI's interactive docs are disabled by default so they are
not exposed unauthenticated. Set `ENABLE_DOCS=true` and restart
if you really want `/docs`, `/redoc`, and `/openapi.json` — and
only on an instance others cannot reach (see
[CAUTION.md](CAUTION.md#interactive-docs)).

## Browser `fetch` fails with a CORS error

There is no CORS middleware, so cross-origin browser clients
cannot call the API. Call it from the same origin (like the
bundled UI), from your backend, or put your own proxy in front.
See [EMBED.md](EMBED.md).

← Back to the [docs index](README.md)
