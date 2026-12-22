<h1 align="center">PornHub Downloader API</h1>
<p align="center"><em>A self-hosted API that resolves PornHub videos into stream and download links</em></p>
<p align="center">
  <a href="https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green">
</p>

---

Paste a `pornhub.com` / `pornhub.org` video page URL and get back
metadata plus per-quality stream/download links — or let the server
pipe the bytes for you with `Range` support for seeking and
resumable downloads. Ships with a browser UI, a CLI, optional API
keys, rate limits, and Docker.

> [!IMPORTANT]
> Unofficial and unaffiliated. Adults only. Only download content
> you have the rights to, respect the site's terms of service and
> your local law, and never use it for private or non-consensual
> content. No warranty is given.

## Features

- **Resolve** — video page URL → metadata + stream/download links
  per quality, via [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- **Byte pipe** — `/api/stream` proxies media with `Range` support
- **HLS fallback** — when the CDN rejects the IP-bound progressive
  URL (HTTP 474), the matching HLS playlist is remuxed through
  ffmpeg instead
- **Browser UI + CLI** — paste-and-pick UI at `/`; `serve`,
  `resolve`, and atomic `download` commands
- **Safety first** — only PornHub pages/CDN hosts, every redirect
  hop re-validated, credential headers never exposed
- **Auth and limits** — optional API keys, per-key/per-IP rate
  limiting, failed-auth throttling, concurrent-stream caps
- **Bounded cache** — LRU resolve cache with in-flight dedup and
  negative caching
- **Tested** — mocked pytest suite (no live network), run in CI

## Quickstart

Needs Python 3.11+ and `ffmpeg` on your `PATH` (the Docker image
installs it for you).

```bash
pip install pornhubdl
pornhubdl serve
```

Or from source:

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m app.cli serve
```

Or with Docker:

```bash
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

Then open <http://localhost:8000/> or call the API:

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4
```

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can reach
> the server can use it as a download proxy. Set `API_KEY` before
> exposing it.

## Endpoints

| Method & path | Purpose |
|---|---|
| `GET /` | Browser UI |
| `GET /health` | Liveness + version |
| `GET /api/resolve?url=...` | Metadata + format links |
| `POST /api/resolve` | Same, JSON body |
| `GET /api/stream?url=...&quality=720` | Range-aware media pipe (`download=1` for attachment) |

## Documentation

Full docs live in [`docs/`](docs/README.md):

- [Getting started](docs/getting-started.md) — install, run, first calls
- [API reference](docs/api-reference.md) — parameters, examples, error codes, CLI
- [Configuration](docs/configuration.md) — every env var, auth, limits, caps
- [How it works](docs/how-it-works.md) — architecture, HLS fallback, security model
- [Deployment](docs/deployment.md) — Docker, production checklist, scaling
- [Development](docs/development.md) — layout, tests, CI, contributing

## Responsible use

Adults only. Only download content you own or have permission to
download, respect PornHub's terms of service and copyright law, and
follow the laws where you live. This project is not affiliated with
PornHub or Aylo.

## License

MIT, see [LICENSE](LICENSE).
