# Documentation

Everything you need to run, use, configure, deploy, and hack on the
**unofficial PornHub API** — a self-hosted FastAPI service (PyPI
package `pornhubdl`) that resolves PornHub video pages into stream
and download links, with a Range-aware byte pipe and an
HLS-via-ffmpeg fallback when the CDN rejects IP-bound progressive
URLs.

> [!IMPORTANT]
> Unofficial and unaffiliated. Adults only. Only download content
> you have the rights to, respect the site's terms of service and
> your local law, and never use it for private or non-consensual
> content. See [CAUTION.md](CAUTION.md).

## Contents

| Page | Purpose |
|---|---|
| [API.md](API.md) | Endpoints, parameters, request/response examples, error codes, auth, rate limits, stream caps, cache, every environment variable, and how it works under the hood |
| [CLI.md](CLI.md) | The `pornhubdl` command: `serve`, `resolve`, and `download`, their flags, examples, and exit behaviour |
| [DEPLOY.md](DEPLOY.md) | Install and run it: pip, Docker, from source, `start.sh`, systemd, nginx, plus the production checklist and scaling notes |
| [EMBED.md](EMBED.md) | Using the API from other apps: curl, JavaScript `fetch`, Python `httpx`, and HTML `<video>` |
| [CAUTION.md](CAUTION.md) | Responsible use: adults only, legal/ToS, rights, and the security warnings to read before exposing it |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 474/HLS fallback, missing ffmpeg, TLS proxies, 401/429/404/400 errors, `.env` pitfalls, port conflicts |

## Where to begin

- **New here?** Start with [DEPLOY.md](DEPLOY.md) to get it
  running, then make your first call with the examples in
  [API.md](API.md) or [EMBED.md](EMBED.md).
- **Integrating a client?** Go straight to [API.md](API.md) for
  the contract and [EMBED.md](EMBED.md) for copy-paste examples.
- **Exposing it beyond localhost?** Read [CAUTION.md](CAUTION.md)
  and the [production checklist](DEPLOY.md#production-checklist),
  and set an `API_KEY` first (see
  [API.md](API.md#auth-and-api-keys)).
- **Something broken?** Check
  [TROUBLESHOOTING.md](TROUBLESHOOTING.md) — including why a
  stream sometimes ignores `Range`
  ([the HLS fallback](API.md#hls-fallback)).
- **Working on the code?** See
  [../CONTRIBUTING.md](../CONTRIBUTING.md).

## Checks

From a source checkout:

```bash
pip install -r requirements-dev.txt
python -m pytest -q
python scripts/selftest.py
```

The pytest suite mocks the extractor, the media fetcher, and the
ffmpeg HLS streamer, so it never touches the live site or needs a
real ffmpeg. `scripts/selftest.py` is the quick smoke check for a
local checkout. See [../CONTRIBUTING.md](../CONTRIBUTING.md) for
details.

← Back to the [project README](../README.md)
