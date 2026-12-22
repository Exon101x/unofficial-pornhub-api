# Development

Project layout, running the tests, CI, and contributing basics.
User-facing docs live in the [docs index](README.md); this page is
for working on the code.

## Project layout

```text
app/
  main.py        FastAPI app, routes, browser UI, stream endpoint
  extractor.py   yt-dlp wrapper (mockable), format picking
  media.py       media fetching: redirect-validating byte pipe
  hls.py         ffmpeg HLS remux streamer (fallback path)
  validation.py  pornhub.com/.org page + CDN media URL guards
  config.py      environment/.env settings with validation
  cache.py       bounded resolve cache (LRU, dedup, negative)
  ratelimit.py   sliding-window rate limiter
  cli.py         serve / resolve / download commands
tests/           pytest suite (mocked extractor/fetcher/streamer)
docs/            this documentation
Dockerfile, docker-compose.yml
.github/workflows/ci.yml
```

The extractor, media fetcher, and HLS streamer are injectable
objects, which is what makes the test suite hermetic.

## Running tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Tests mock the extractor, the media fetcher, and the ffmpeg HLS
streamer, so they never touch the live site or need a real ffmpeg.
Keep it that way: new behavior gets a mocked test, not a live one.

Useful areas already covered: URL validation (including
lookalike-host and SSRF cases), resolve response shape, auth and
failed-auth throttling, rate limits, Range streaming, the
474 → HLS fallback, redirect re-validation, cache bounds, and CLI
atomic downloads.

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs the test suite on
Python 3.11 and 3.12 for every push, with least-privilege
`permissions: contents: read`.

[![CI](https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml/badge.svg)](https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml)

## Contributing basics

- Keep the security invariants intact: page/media URL validation,
  redirect re-validation, header allowlisting, generic client
  errors. The [security model](how-it-works.md#security-model)
  explains why each exists.
- New configuration knobs go in `app/config.py` (with validation),
  `.env.example`, `docker-compose.yml`, and
  [Configuration](configuration.md) — all four.
- Behavior changes update the docs in the same change: endpoint or
  parameter changes in the [API reference](api-reference.md),
  architecture changes in [How it works](how-it-works.md).
- Dependencies are pinned in `requirements.txt` and
  `pyproject.toml`; keep the two in sync.

← Back to the [docs index](README.md)
