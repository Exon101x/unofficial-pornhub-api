# Deploy

Install and run the API — pip, Docker, from source, `start.sh`,
systemd, or behind nginx — plus the production checklist, TLS/proxy
notes, and scaling guidance. Before exposing it beyond localhost,
read [CAUTION.md](CAUTION.md). Every configuration knob is defined
in [API.md](API.md#environment-variables).

## Requirements

- Python 3.11+
- `ffmpeg` on your `PATH` — used for the
  [HLS fallback](API.md#hls-fallback). The Docker image installs
  it for you.

## Install from PyPI

```bash
pip install pornhubdl
pornhubdl serve
```

The `pornhubdl` command provides `serve`, `resolve`, and
`download` subcommands (see [CLI.md](CLI.md)); `pornhub-api` is an
alias for the same entry point. An `API_KEY` and other settings
can be supplied via environment variables or a `.env` file in the
working directory:

```bash
API_KEY=your-secret-key pornhubdl serve --host 127.0.0.1 --port 8000
```

Then open <http://localhost:8000/> for the browser UI — paste a
video page URL, pick a quality, stream or download — or call the
API:

```bash
curl "http://localhost:8000/health"
# {"status":"ok","version":"0.1.0"}
```

## Docker

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

- The image installs `ffmpeg` (needed for the
  [HLS fallback](API.md#hls-fallback)) and runs as a non-root
  user with a healthcheck.
- Compose forwards every configuration variable from `.env` and
  runs the container read-only with all capabilities dropped and
  `no-new-privileges`.
- The API listens on `PORT` (default `8000`), published on the
  same host port.

## From source

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m pornhubdl.cli serve
```

`.env` in the working directory is loaded at startup; real
environment variables take precedence over it. Equivalently, run
uvicorn directly against the app:

```bash
uvicorn pornhubdl.main:app --host 127.0.0.1 --port 8000
```

Note that with bare `uvicorn` the `--host`/`--port` flags (not
`HOST`/`PORT`) decide the bind, while the other environment
variables still apply.

## `start.sh`

A source checkout includes [`start.sh`](../start.sh), a small
launcher for running the server without remembering the module
path:

```bash
./start.sh
```

Configuration still comes from the environment / `.env` as above.
Read the script before use and adjust it to your checkout,
virtualenv, and bind settings — and set `API_KEY` before exposing
the result beyond localhost.

## systemd

A source checkout includes
[`pornhubdl.service`](../pornhubdl.service), a systemd unit for
running the server as a managed service. Review and edit it first
— paths, user, working directory, and environment (especially
`API_KEY`, `HOST`, and `PORT`) must match your machine — then
install and enable it:

```bash
sudo cp pornhubdl.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pornhubdl
systemctl status pornhubdl
curl http://localhost:8000/health
```

Keep `HOST=127.0.0.1` in the unit if a reverse proxy (below) is
the only thing that should reach the API.

## nginx reverse proxy

A source checkout includes
[`nginx.conf.example`](../nginx.conf.example) as a starting point
for putting the API behind nginx. Adapt the server name, TLS
certificates, and upstream port to your setup, keep the API
itself bound to loopback (`HOST=127.0.0.1`), and test before
reloading:

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Two things to keep in mind behind any reverse proxy:

- Terminate TLS at the proxy and keep the API on loopback or a
  private network.
- `X-Forwarded-For` is ignored by the API, so unauthenticated
  clients share the proxy's rate-limit bucket — require
  `API_KEY` there (see [API.md](API.md#rate-limits)).

## Configuration summary

The settings you will touch most when deploying:

| Variable | Default | Deploy note |
|---|---|---|
| `HOST` | `0.0.0.0` | Use `127.0.0.1` behind a reverse proxy |
| `PORT` | `8000` | Bind port |
| `API_KEY` | _(empty)_ | Set before exposing beyond localhost |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-key (or per-IP) request limit |
| `MAX_CONCURRENT_STREAMS` | `4` | Size for your egress budget |
| `ENABLE_DOCS` | `false` | Leave off in production |
| `NO_CHECK_CERTIFICATES` | `false` | Only for TLS-intercepting proxies (below) |

Full table, `.env` rules, auth, limits, caps, and cache:
[API.md](API.md#environment-variables).

## Production checklist

- [ ] **Set `API_KEY`.** With it empty and a non-loopback bind,
      anyone who can reach the server can use it as a download
      proxy. The server logs a warning in that configuration.
- [ ] **Bind deliberately.** `HOST=0.0.0.0` (default) listens on
      all interfaces; use `HOST=127.0.0.1` behind a reverse
      proxy.
- [ ] **Terminate TLS at a reverse proxy** (nginx, Caddy, …) and
      keep the API itself on loopback or a private network.
- [ ] **Remember `X-Forwarded-For` is ignored.** Behind a proxy,
      unauthenticated clients share the proxy's rate-limit
      bucket — another reason to require `API_KEY` there.
- [ ] **Size the stream caps** for your egress budget:
      `MAX_CONCURRENT_STREAMS`,
      `MAX_CONCURRENT_STREAMS_PER_IDENTITY`, and optionally
      `MAX_STREAM_BYTES` / `MAX_STREAM_SECONDS`.
- [ ] **Leave `ENABLE_DOCS=false`** unless you want FastAPI's
      interactive docs exposed unauthenticated.
- [ ] **Leave `NO_CHECK_CERTIFICATES=false`** unless you are
      behind a TLS-intercepting proxy (below).
- [ ] **Monitor `/health`** — it returns
      `{"status":"ok","version":"0.1.0"}` and reveals nothing
      else.

## TLS and proxies

- Normal deployments need no special settings: yt-dlp, the media
  proxy, and ffmpeg all verify TLS.
- Behind a **TLS-intercepting proxy** whose CA cannot be verified
  by the bundled trust stores, set `NO_CHECK_CERTIFICATES=true`.
  This skips TLS verification in yt-dlp, the media proxy, and
  ffmpeg's HLS playlist fetch. It is a deliberate, opt-in
  tradeoff — prefer installing the proxy CA properly where you
  can. See [CAUTION.md](CAUTION.md).
- If extraction and media fetch leave through **different egress
  IPs**, expect the CDN to reject progressive URLs (HTTP 474);
  the [HLS fallback](API.md#hls-fallback) covers this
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
  run a single instance per public endpoint, or accept that
  limits apply per instance behind a load balancer.
- **Timeouts:** `EXTRACT_TIMEOUT_SECONDS` bounds yt-dlp's socket
  timeout (extraction is abandoned after that + 15s; the thread
  finishes in the background), and `UPSTREAM_TIMEOUT_SECONDS`
  bounds media connect/idle-read and ffmpeg's first chunk.

← Back to the [docs index](README.md)
