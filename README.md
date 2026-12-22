<h1 align="center">PornHub API</h1>
<p align="center"><em>A self-hosted API that resolves PornHub video pages into stream and download links</em></p>
<p align="center">
  <a href="https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://pypi.org/project/pornhubdl/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/pornhubdl.svg"></a>
  <a href="https://pypi.org/project/pornhubdl/"><img alt="PyPI pyversions" src="https://img.shields.io/pypi/pyversions/pornhubdl.svg"></a>
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green">
</p>

---

Paste a `pornhub.com` / `pornhub.org` video page URL and get back
metadata plus per-quality stream/download links — or let the server
pipe the bytes for you with `Range` support for seeking and
resumable downloads. Ships with a browser UI, a CLI, optional API
keys, rate limits, and Docker.

## Disclaimer

> [!IMPORTANT]
> Unofficial and unaffiliated with PornHub or Aylo. Adults only.
> Only download content you have the rights to, respect the site's
> terms of service and your local law, and never use it for private
> or non-consensual content. No warranty is given. Read
> [docs/CAUTION.md](docs/CAUTION.md) before running or exposing it.

## Features

| Feature | What it does |
|---|---|
| **Resolve** | Video page URL → metadata + stream/download links per quality, via [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| **Byte pipe** | `/api/stream` proxies media with `Range` support for seeking and resumable downloads |
| **HLS fallback** | When the CDN rejects the IP-bound progressive URL (HTTP 474), the matching HLS playlist is remuxed through ffmpeg instead |
| **Browser UI + CLI** | Paste-and-pick UI at `/`; `serve`, `resolve`, and atomic `download` commands |
| **Safety first** | Only PornHub pages/CDN hosts, every redirect hop re-validated, credential headers never exposed |
| **Auth and limits** | Optional API keys, per-key/per-IP rate limiting, failed-auth throttling, concurrent-stream caps |
| **Bounded cache** | LRU resolve cache with in-flight dedup and negative caching |
| **Tested** | Mocked pytest suite (no live network), run in CI |

## Quickstart

Needs Python 3.11+ and `ffmpeg` on your `PATH` (the Docker image
installs it for you).

Install from PyPI:

```bash
pip install pornhubdl
pornhubdl serve
```

Or with Docker:

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

Or from source:

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m pornhubdl.cli serve
```

Then open <http://localhost:8000/> or call the API:

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4
```

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can reach
> the server can use it as a download proxy. Set `API_KEY` before
> exposing it. See [docs/DEPLOY.md](docs/DEPLOY.md).

## Endpoints

| Method & path | Purpose |
|---|---|
| `GET /` | Browser UI |
| `GET /health` | Liveness + version |
| `GET /api/resolve?url=...` | Metadata + format links |
| `POST /api/resolve` | Same, JSON body |
| `GET /api/stream?url=...&quality=720` | Range-aware media pipe (`download=1` for attachment) |
| `HEAD /api/stream` | Cheap probe (auth + rate limit only, no resolve/fetch) |

Full parameters, examples, and error codes: [docs/API.md](docs/API.md).

## How it works

1. **Validate.** Only `pornhub.com` / `pornhub.org` video page URLs
   are accepted; everything else is a `400 invalid_url` before any
   network access.
2. **Resolve.** yt-dlp extracts metadata and formats (progressive
   MP4 and HLS variants per quality), with bounded concurrency and
   a bounded resolve cache.
3. **Serve.** `/api/resolve` returns metadata + signed links;
   `/api/stream` pipes the bytes through this server so players can
   seek and downloads can resume. If the CDN rejects the
   IP-bound progressive URL (HTTP 474 or 5xx, or a network
   failure), the matching HLS playlist is remuxed through
   `ffmpeg -c copy` instead.

Architecture and security model in detail:
[docs/API.md](docs/API.md#how-it-works).

## Docs

Full docs live in [`docs/`](docs/README.md):

- [API](docs/API.md) — endpoints, parameters, errors, auth, every env var
- [CLI](docs/CLI.md) — `pornhubdl serve` / `resolve` / `download`
- [Deploy](docs/DEPLOY.md) — pip, Docker, source, systemd, nginx, production checklist
- [Embed](docs/EMBED.md) — using the API from curl, JavaScript, Python, and HTML `<video>`
- [Caution](docs/CAUTION.md) — responsible use, legal/ToS, security warnings
- [Troubleshooting](docs/TROUBLESHOOTING.md) — 474/HLS fallback, 401, 429, 404, and other common failures

## Behaviour notes

- Direct format links are signed and expire; resolve again when one
  stops working, or use `/api/stream`.
- On the HLS fallback path `Range` is ignored and the response is
  always `200` with no `Content-Length` — seeking and resumable
  downloads need the progressive path.
- `?api_key=` is accepted **only** on `/api/stream` (so
  `<video src>` links work); everywhere else send the `X-API-Key`
  header.
- There is no CORS middleware: cross-origin browser clients cannot
  call the API. The bundled UI is same-origin.
- FastAPI's interactive docs (`/docs`, `/redoc`, `/openapi.json`)
  are disabled unless `ENABLE_DOCS=true`.
- `X-Forwarded-For` is ignored, so behind a reverse proxy
  unauthenticated clients share the proxy's rate-limit bucket —
  use `API_KEY` there.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests, the
security invariants that must stay intact, and the release process.
Notable changes are recorded in [CHANGELOG.md](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).
