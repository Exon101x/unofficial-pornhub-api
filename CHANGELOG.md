# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Release workflow: tagging `vX.Y.Z` triggers the publish and
  release workflows (see [CONTRIBUTING.md](CONTRIBUTING.md)).
- `start.sh` launcher, `pornhubdl.service` systemd unit, and
  `nginx.conf.example` reverse-proxy example for source
  deployments (see [docs/DEPLOY.md](docs/DEPLOY.md)).
- `scripts/selftest.py` smoke check for a local checkout.

### Changed

- Python package renamed `app` → `pornhubdl`, matching the PyPI
  distribution name. Code references are now
  `python -m pornhubdl.cli`, `uvicorn pornhubdl.main:app`, and
  the version lives in `pornhubdl/__init__.py`. The console
  scripts are `pornhubdl` and `pornhub-api`. Version unchanged
  (0.1.0).
- Documentation reorganised: the old getting-started /
  api-reference / configuration / how-it-works / deployment /
  development pages are folded into
  [docs/API.md](docs/API.md), [docs/CLI.md](docs/CLI.md),
  [docs/DEPLOY.md](docs/DEPLOY.md), [docs/EMBED.md](docs/EMBED.md),
  [docs/CAUTION.md](docs/CAUTION.md), and
  [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md), indexed from
  [docs/README.md](docs/README.md). Added this changelog and
  [CONTRIBUTING.md](CONTRIBUTING.md).

## [0.1.0] - 2026-12-22

### Added

- Initial release: self-hosted FastAPI service resolving
  `pornhub.com` / `pornhub.org` video pages to metadata and
  per-quality stream/download links via yt-dlp
  (`GET`/`POST /api/resolve`), with a browser UI at `/` and
  `/health` for liveness.
- Range-aware byte pipe at `GET /api/stream` (seeking, resumable
  downloads, `download=1` attachment, cheap `HEAD` probe).
- HLS-via-ffmpeg fallback: when the CDN rejects the IP-bound
  progressive URL (HTTP 474, 5xx, or network failure), the
  matching HLS playlist is remuxed through ffmpeg instead.
- CLI (`serve` / `resolve` / `download`) with atomic `.part`
  downloads and the same HLS fallback.
- Optional API key auth (`X-API-Key` header; `?api_key=` only on
  `/api/stream`), per-key/per-IP rate limiting, failed-auth
  throttling, concurrent-stream caps, and optional per-stream
  byte/duration caps.
- Bounded LRU resolve cache with in-flight dedup and negative
  caching.
- Environment/`.env` configuration with startup validation,
  Docker image and Compose setup (non-root, read-only, dropped
  capabilities), and a mocked pytest suite run in CI.
- Documentation set under `docs/`.

### Fixed

- Security audit fixes: unknown quality now returns
  `400 invalid_quality` instead of silently serving the best
  format; `?api_key=` is accepted only on `/api/stream`;
  FastAPI's `/docs` are off by default; `.env` in the working
  directory is actually loaded at startup; plus URL/media
  validation, redirect re-validation, header allowlisting, and
  generic client errors throughout.

### Changed

- Published to PyPI as [`pornhubdl`](https://pypi.org/project/pornhubdl/)
  after the original `phdl` name was rejected.

[Unreleased]: https://github.com/Exon101x/unofficial-pornhub-api/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Exon101x/unofficial-pornhub-api/releases/tag/v0.1.0
