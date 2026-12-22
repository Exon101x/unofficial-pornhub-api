# Documentation

Everything you need to run, use, configure, deploy, and hack on the
**unofficial PornHub downloader API** — a self-hosted service that
resolves PornHub video pages into stream and download links.

> [!IMPORTANT]
> Unofficial and unaffiliated. Adults only. Only download content you
> have the rights to, respect the site's terms of service and your
> local law, and never use it for private or non-consensual content.

## Contents

| Page | What's in it |
|---|---|
| [Getting started](getting-started.md) | Install, run locally or with Docker, first resolve/stream calls |
| [API reference](api-reference.md) | Endpoints, parameters, request/response examples, error codes, CLI |
| [Configuration](configuration.md) | Every environment variable, `.env` usage, auth, rate limits, stream caps |
| [How it works](how-it-works.md) | Architecture, extractor, progressive vs HLS fallback, Range, caching, security model |
| [Deployment](deployment.md) | Docker/compose, production checklist, TLS proxies, scaling notes |
| [Development](development.md) | Project layout, running tests, CI, contributing |

## Quick links

- New here? Start with [Getting started](getting-started.md).
- Integrating a client? Go straight to the [API reference](api-reference.md).
- Exposing it beyond localhost? Read [Deployment](deployment.md) and
  set an `API_KEY` first (see [Configuration](configuration.md#auth-and-api-keys)).
- Curious why a stream sometimes ignores `Range`? See
  [How it works](how-it-works.md#hls-fallback).

← Back to the [project README](../README.md)
