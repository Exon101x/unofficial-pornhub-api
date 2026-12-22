# Contributing

Thanks for helping out. This page covers local setup, running the
tests, the security invariants that must stay intact, and how
releases are cut. User-facing docs live in
[docs/README.md](docs/README.md); please read
[docs/CAUTION.md](docs/CAUTION.md) too — adults only, and only
ever test with content you have the rights to.

## Project layout

```text
pornhubdl/
  __init__.py    package version (__version__, single source of truth)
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
scripts/         selftest.py smoke check
docs/            user documentation
Dockerfile, docker-compose.yml, start.sh, pornhubdl.service, nginx.conf.example
.github/workflows/ci.yml, publish and release workflows
```

The extractor, media fetcher, and HLS streamer are injectable
objects, which is what makes the test suite hermetic.

## Setup

Needs Python 3.11+; `ffmpeg` on your `PATH` is only needed to
exercise the HLS fallback manually (tests mock it).

```bash
git clone https://github.com/Exon101x/unofficial-pornhub-api.git
cd unofficial-pornhub-api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # optional, edit API_KEY etc.
python -m pornhubdl.cli serve
```

Equivalently: `uvicorn pornhubdl.main:app --host 127.0.0.1 --port 8000`.

## Running tests

```bash
python -m pytest -q
python scripts/selftest.py
```

Tests mock the extractor, the media fetcher, and the ffmpeg HLS
streamer, so they never touch the live site or need a real
ffmpeg. Keep it that way: new behaviour gets a mocked test, not a
live one. Run both checks before opening a PR.

Useful areas already covered: URL validation (including
lookalike-host and SSRF cases), resolve response shape, auth and
failed-auth throttling, rate limits, Range streaming, the
474 → HLS fallback, redirect re-validation, cache bounds, and CLI
atomic downloads.

CI (`.github/workflows/ci.yml`) runs the test suite on Python
3.11 and 3.12 for every push, with least-privilege
`permissions: contents: read`.

[![CI](https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml/badge.svg)](https://github.com/Exon101x/unofficial-pornhub-api/actions/workflows/ci.yml)

## Security invariants

These are load-bearing; do not weaken them in a PR without
discussing it first. The [security model](docs/API.md#security-model)
explains why each exists.

- **URL validation.** Only `pornhub.com` / `pornhub.org` video
  pages are resolved, and the proxy only fetches
  extractor-returned media URLs from PornHub CDN hosts over
  HTTPS. Lookalike hosts, embedded credentials/userinfo, and
  non-443 media ports are rejected.
- **Redirect re-validation.** Redirects are followed manually
  (≤3 hops) and every hop is re-validated the same way;
  credential headers are dropped when a redirect crosses hosts.
- **Header allowlist.** Resolve/CLI responses carry only
  allowlisted `http_headers`; credential headers (`Cookie`,
  `Authorization`, …) are stripped from responses and never
  passed to ffmpeg. CR/LF/control characters are stripped from
  header values.
- **Generic errors.** Client-facing error messages stay generic;
  detail that can contain signed URLs is logged server-side
  only.
- **Auth and limits.** Constant-time key comparison,
  failed-auth throttling, per-identity rate limits, and
  concurrent-stream caps stay in place; `?api_key=` remains
  accepted only on `/api/stream`, and FastAPI's docs stay off by
  default.
- **UI safety.** The browser UI renders metadata with
  `textContent` (no `innerHTML`), validates link URLs, keeps the
  API key in `sessionStorage`, and is served with a CSP.

## Adding a configuration knob

A new setting is not done until it exists in **all** of these:

- [ ] `pornhubdl/config.py` — parsed and validated, with a sane
      default; invalid values fail startup naming the variable
- [ ] `.env.example` — documented with its default
- [ ] `docker-compose.yml` — forwarded into the container
- [ ] [docs/API.md](docs/API.md#environment-variables) — row in
      the environment variable table (and
      [docs/DEPLOY.md](docs/DEPLOY.md) if it affects deployment)

## Documentation rule

Behaviour changes update the docs **in the same change**:
endpoint/parameter/error changes in [docs/API.md](docs/API.md),
CLI changes in [docs/CLI.md](docs/CLI.md), deployment changes in
[docs/DEPLOY.md](docs/DEPLOY.md), embedding changes in
[docs/EMBED.md](docs/EMBED.md), and notable changes in
[CHANGELOG.md](CHANGELOG.md) under *Unreleased*. Every docs page
keeps its title, intro, and back-to-index link, and every
relative link must resolve.

Dependencies are pinned in `requirements.txt` and
`pyproject.toml`; keep the two in sync.

## Pull requests

- Keep PRs focused: one fix or feature per PR, with mocked tests
  for new behaviour.
- Describe what changed and why; call out any change to the
  security invariants, configuration, or public API surface.
- Make sure `python -m pytest -q` and
  `python scripts/selftest.py` pass, and CI is green.
- Do not commit secrets, real API keys, `.env`, or signed media
  URLs — in code, tests, docs, or PR descriptions.

## Releasing

The package is published to PyPI as
[`pornhubdl`](https://pypi.org/project/pornhubdl/) via Trusted
Publishing (OIDC) — no API token is stored in the repo or in
GitHub secrets.

One-time setup on PyPI, before the first release: add a *pending
publisher* at <https://pypi.org/manage/account/publishing/> with
project name `pornhubdl`, owner `Exon101x`, repository
`unofficial-pornhub-api`, workflow `publish.yml`, environment
`pypi`.

To cut a release:

1. Bump `__version__` in `pornhubdl/__init__.py` (the single
   source of truth; `pyproject.toml` reads it dynamically).
2. Move the *Unreleased* notes in [CHANGELOG.md](CHANGELOG.md)
   under the new version with today's date.
3. Commit, push, and tag `vX.Y.Z` (e.g. `v0.1.0`); pushing the
   tag triggers the publish and release workflows, which build
   the sdist and wheel and upload them to PyPI.
4. Verify with `pip install pornhubdl` in a clean environment
   and `pornhubdl serve` + `curl http://localhost:8000/health`.
