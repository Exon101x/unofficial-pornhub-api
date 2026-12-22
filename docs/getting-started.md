# Getting started

Install the API, run it locally or with Docker, and make your first
resolve and stream calls. For every endpoint and parameter, see the
[API reference](api-reference.md); for every knob, see
[Configuration](configuration.md).

## Requirements

- Python 3.11+
- `ffmpeg` on your `PATH` — used for the
  [HLS fallback](how-it-works.md#hls-fallback). The Docker image
  installs it for you.

## Install from PyPI

```bash
pip install pornhubdl
pornhubdl serve
```

The `pornhubdl` command provides `serve`, `resolve`, and `download`
subcommands (see the [API reference](api-reference.md#cli)). An
`API_KEY` and other settings can be supplied via environment
variables or a `.env` file in the working directory.

## Run locally from source

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m app.cli serve
```

`.env` in the working directory is loaded at startup; real
environment variables take precedence over it.

Then open <http://localhost:8000/> for the browser UI — paste a video
page URL, pick a quality, stream or download — or call the API:

```bash
curl "http://localhost:8000/health"
# {"status":"ok","version":"0.1.0"}
```

## Run with Docker

```bash
cp .env.example .env   # set API_KEY if you expose it beyond localhost
docker compose up --build
```

Compose forwards every configuration variable and runs the container
read-only with all capabilities dropped. See
[Deployment](deployment.md) before exposing it publicly.

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can reach
> the server can use it as a download proxy. The server logs a
> warning in that configuration; set `API_KEY` before exposing it.

## First resolve

Turn a video page URL into metadata plus per-quality links:

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
```

You get back the title, duration, thumbnail, and a `formats` list
(progressive MP4 and HLS variants per quality), each with a direct
signed `url` and the `http_headers` the CDN expects. Full response
shape: [API reference](api-reference.md#get-apiresolveurl-and-post-apiresolve).

## First stream / download

Pipe the bytes through the server instead of using the direct link —
this supports `Range`, so players can seek and downloads can resume:

```bash
# Stream / play at 720p
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4

# Resumable download at 1080p
curl -C - "http://localhost:8000/api/stream?url=<page-url>&quality=1080&download=1" -o video.mp4
```

Or skip HTTP entirely with the CLI:

```bash
python -m app.cli resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
python -m app.cli download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
```

## Next steps

- [API reference](api-reference.md) — parameters, errors, CLI details
- [Configuration](configuration.md) — API keys, limits, cache, caps
- [Deployment](deployment.md) — production checklist

← Back to the [docs index](README.md)
