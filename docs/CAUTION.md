# Caution: responsible use

Read this before running the API, and again before exposing it to
anyone else. It covers who may use it, what you may download, and
the security settings that keep a self-hosted instance from
becoming someone else's download proxy.

## Adults only

This project deals with adult content. Use it only if you are of
legal age to view such content where you live, and never make an
instance available to minors. If you embed it in another app (see
[EMBED.md](EMBED.md)), age-gating that app is your responsibility.

## Legal and terms of service

- **Only download content you have the rights to** — content you
  own, created, or have explicit permission to download and use.
- Respect PornHub's terms of service and copyright law.
- Follow the laws where you live; they differ, and "the tool made
  it easy" is not a defence.
- **Never** use it for private, leaked, or non-consensual content,
  or to redistribute content you do not have rights to.
- Private, removed, members-only, or age-restricted videos are
  reported as unavailable; do not try to work around access
  controls.

## Unofficial and unaffiliated

This is an unofficial, community project. It is not affiliated
with, endorsed by, or connected to PornHub or Aylo. It depends on
[yt-dlp](https://github.com/yt-dlp/yt-dlp) extraction and on the
site's current page/CDN behaviour, either of which can change or
break without notice. No warranty is given (see
[../LICENSE](../LICENSE)).

## Security warnings

### Set an API key before exposing it

With `API_KEY` empty and a non-loopback bind (`HOST=0.0.0.0` is
the default), **anyone who can reach the server can use it as a
download proxy** — your bandwidth, your IP, your problem. The
server logs a warning in that configuration, but it will still
serve. Before exposing it beyond localhost:

- Set `API_KEY` (comma-separated for several keys) and send it as
  the `X-API-Key` header. See
  [API.md](API.md#auth-and-api-keys).
- Prefer `HOST=127.0.0.1` behind a TLS-terminating reverse proxy
  (see [DEPLOY.md](DEPLOY.md)).
- Size the rate limit and stream caps for your egress budget:
  `RATE_LIMIT_PER_MINUTE`, `MAX_CONCURRENT_STREAMS`,
  `MAX_CONCURRENT_STREAMS_PER_IDENTITY`, and optionally
  `MAX_STREAM_BYTES` / `MAX_STREAM_SECONDS`.

The proxy itself is hardened against becoming an open relay — it
only resolves `pornhub.com` / `pornhub.org` video pages, only
fetches extractor-returned media from PornHub CDN hosts over
HTTPS, and re-validates every redirect hop (see the
[security model](API.md#security-model)) — but an unauthenticated
instance is still a free, abusable download service on your
network.

### Treat keys and signed URLs as secrets

- Never ship a real `API_KEY` in public front-end code; anyone
  who can view the page can extract and reuse it.
- `?api_key=` is accepted only on `/api/stream` (for
  `<video src>`), because URLs leak into history, logs, and
  referrers. The server redacts it from its own access logs;
  other systems in the path may not. Rotate keys that have been
  shared in URLs.
- Direct format links from `/api/resolve` are signed and expire;
  treat them like temporary credentials, not public URLs.

### `NO_CHECK_CERTIFICATES`

`NO_CHECK_CERTIFICATES=true` disables TLS verification in yt-dlp,
the media proxy, and ffmpeg's HLS playlist fetch. It exists only
for TLS-intercepting proxies whose CA cannot be verified, and it
removes your protection against man-in-the-middle tampering on
those connections. Leave it `false` unless you have no other
option, and prefer installing the proxy CA properly. See
[DEPLOY.md](DEPLOY.md#tls-and-proxies).

### Interactive docs

`ENABLE_DOCS=true` exposes FastAPI's `/docs`, `/redoc`, and
`/openapi.json` **unauthenticated**, next to the API. Leave it
off on any instance others can reach.

### Behind a reverse proxy

`X-Forwarded-For` is ignored, so unauthenticated clients behind a
proxy share the proxy's rate-limit bucket and failed-auth
throttling is per proxy IP. That is another reason to require
`API_KEY` there: per-key identities keep limits meaningful.

← Back to the [docs index](README.md)
