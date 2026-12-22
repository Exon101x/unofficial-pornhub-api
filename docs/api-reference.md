# API reference

Endpoints, parameters, examples, and error codes. Auth and limits are
covered in [Configuration](configuration.md); the machinery behind
`/api/stream` is explained in [How it works](how-it-works.md).

## Endpoints at a glance

| Method & path | Purpose |
|---|---|
| `GET /` | Browser UI: paste a URL, pick a quality, stream or download |
| `GET /health` | Liveness + version |
| `GET /api/resolve?url=...` | Resolve a video page to metadata + format links |
| `POST /api/resolve` | Same, with a JSON body |
| `GET /api/stream?url=...` | Pipe media bytes with `Range` support |
| `HEAD /api/stream` | Cheap probe (auth + rate limit only, no resolve/fetch) |

There is no CORS middleware: cross-origin browser clients cannot call
the API. The bundled UI is same-origin. FastAPI's interactive docs
(`/docs`, `/redoc`, `/openapi.json`) are disabled unless
`ENABLE_DOCS=true`, since they would otherwise be exposed
unauthenticated.

## Errors

All errors use one shape. Error messages are generic; detail (which
can contain signed URLs) is logged server-side only.

```json
{"error": {"code": "invalid_url", "message": "only pornhub.com / pornhub.org video page URLs are accepted"}}
```

| Status | Code | Meaning |
|---|---|---|
| 400 | `invalid_url` | Not a `pornhub.com` / `pornhub.org` video page URL |
| 400 | `invalid_quality` | Quality is not a height (`720`/`720p`) or a known quality label |
| 401 | `unauthorized` | Missing or wrong `X-API-Key` (when `API_KEY` is set) |
| 404 | `video_unavailable` / `format_not_found` | Private/removed video, or unknown `format_id` |
| 416 | `range_not_satisfiable` | Requested `Range` cannot be satisfied (passed through from the CDN) |
| 429 | `rate_limited` / `too_many_streams` | Too many requests, failed auth attempts, or concurrent streams; see the `Retry-After` header |
| 502 | `extractor_failed` / `upstream_failed` | yt-dlp or the media host failed |

## `GET /health`

```bash
curl http://localhost:8000/health
# {"status":"ok","version":"0.1.0"}
```

## `GET /api/resolve?url=...` and `POST /api/resolve`

```bash
curl "http://localhost:8000/api/resolve?url=https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

curl -X POST http://localhost:8000/api/resolve \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: your-key' \
  -d '{"url": "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"}'
```

Response (trimmed):

```json
{
  "id": "phXXXXXXXXX",
  "title": "Example Video",
  "duration": 612,
  "thumbnail": "https://ei.phncdn.com/...",
  "uploader": "example",
  "view_count": 12345,
  "webpage_url": "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX",
  "formats": [
    {
      "format_id": "720",
      "quality": "720p",
      "height": 720,
      "width": 1280,
      "ext": "mp4",
      "protocol": "https",
      "filesize": 104857600,
      "tbr": 2000,
      "url": "https://ev.phncdn.com/...",
      "http_headers": {"User-Agent": "...", "Referer": "https://www.pornhub.com/..."}
    },
    {
      "format_id": "720-hls",
      "quality": "720p",
      "protocol": "m3u8_native",
      "url": "https://hv-h.phncdn.com/.../playlist.m3u8",
      "http_headers": {"User-Agent": "...", "Referer": "https://www.pornhub.com/..."}
    }
  ]
}
```

Notes:

- Direct `url` links are signed and expire; resolve again when one
  stops working, or use the stream proxy below.
- Each format carries the allowlisted `http_headers` the CDN expects
  with its URL — send them if you fetch the link yourself.
  Credential headers such as `Cookie` and `Authorization` are
  stripped from this response, though the stream proxy still sends
  them upstream.
- Formats come in progressive (`https`, mp4) and HLS
  (`m3u8_native`) variants per quality. Why both exist:
  [How it works](how-it-works.md#progressive-vs-hls).

## `GET /api/stream?url=...&quality=720`

Pipes the media bytes through this server with `Range` support, so
players can seek and download managers can resume.

| Parameter | Required | Meaning |
|---|---|---|
| `url` | yes | The video page URL |
| `quality` | no | e.g. `360`, `720`, `1080` — best at or below that height; if every format is above it, the lowest available is used. An unknown quality label is a `400 invalid_quality` |
| `format_id` | no | Exact format from `/api/resolve` (wins over `quality`; unknown ids are `404 format_not_found`) |
| `download=1` | no | Send `Content-Disposition: attachment` |
| `api_key` | no | Only accepted on this endpoint, so `<video src>` links work (see [Configuration](configuration.md#auth-and-api-keys)) |

```bash
# Stream / play
curl "http://localhost:8000/api/stream?url=<page-url>&quality=720" -o video.mp4

# Resumable download
curl -C - "http://localhost:8000/api/stream?url=<page-url>&quality=1080&download=1" -o video.mp4
```

Behavior worth knowing:

- The proxy never fetches arbitrary URLs — only the media URL the
  extractor returned for a validated page, only from PornHub CDN
  hosts over HTTPS, re-validating every redirect hop. Details:
  [How it works](how-it-works.md#security-model).
- Concurrent streams are capped (`MAX_CONCURRENT_STREAMS`, per
  identity too); excess requests get `429 too_many_streams`.
  Optional per-stream byte/duration caps cut streams off mid-flight
  when set.
- `HEAD /api/stream` is answered cheaply (auth and rate limit only,
  no resolve or fetch).
- If the CDN rejects the progressive URL, the matching HLS playlist
  is remuxed through ffmpeg instead — on that path `Range` is
  ignored and the response is always `200`. See
  [HLS fallback](how-it-works.md#hls-fallback).

## CLI

```bash
python -m app.cli serve --host 0.0.0.0 --port 8000
python -m app.cli resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
python -m app.cli download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
```

`download` uses the same fallback as `/api/stream`: if the
progressive URL is rejected (474/5xx/network) and an HLS format
exists at the chosen quality, it downloads via ffmpeg instead. The
file is written to `<output>.part` and renamed into place only on
success, so failures never leave a truncated file or clobber an
existing one.

← Back to the [docs index](README.md)
