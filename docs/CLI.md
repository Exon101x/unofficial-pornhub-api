# CLI

The `pornhubdl` command runs the server, resolves a video page to
JSON, or downloads a video directly — no HTTP server needed for
the last two. It is installed by `pip install pornhubdl` (the
`pornhub-api` console script is an alias for the same entry
point); from a source checkout, `python -m pornhubdl.cli` is
equivalent.

```bash
pornhubdl serve
pornhubdl resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
pornhubdl download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
```

All three subcommands read the same configuration as the server:
environment variables, with `.env` in the working directory
loaded first (real environment variables win). That matters most
for `HOST`/`PORT` (`serve`) and for `EXTRACT_TIMEOUT_SECONDS`,
`EXTRACTOR_MAX_CONCURRENCY`, `UPSTREAM_TIMEOUT_SECONDS`, and
`NO_CHECK_CERTIFICATES` (`resolve`/`download`). See the
[environment variable table](API.md#environment-variables).
`resolve` and `download` talk to PornHub directly, so no
`API_KEY` is involved.

## `pornhubdl serve`

Run the API server (uvicorn serving `pornhubdl.main:app`).

| Flag | Default | Meaning |
|---|---|---|
| `--host` | `$HOST` (`0.0.0.0`) | Bind address; overrides `HOST` |
| `--port` | `$PORT` (`8000`) | Bind port; overrides `PORT` |

```bash
pornhubdl serve                      # HOST/PORT from env or .env
pornhubdl serve --host 127.0.0.1 --port 8000
python -m pornhubdl.cli serve --host 0.0.0.0 --port 8000
```

Then open <http://localhost:8000/> for the browser UI. For
production setups (Docker, systemd, nginx) see
[DEPLOY.md](DEPLOY.md).

> [!WARNING]
> With `API_KEY` empty and a non-loopback bind, anyone who can
> reach the server can use it as a download proxy. The server
> logs a warning in that configuration; set `API_KEY` before
> exposing it. See [CAUTION.md](CAUTION.md).

## `pornhubdl resolve`

Resolve a video page and print the result as JSON (indented),
with the same redaction as `/api/resolve`: credential headers
such as `Cookie` and `Authorization` are stripped, only
allowlisted `http_headers` remain.

```bash
pornhubdl resolve "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"
```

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
    }
  ]
}
```

Direct `url` links are signed and expire; resolve again when one
stops working. Full response shape: [API.md](API.md).

## `pornhubdl download`

Download a video to a file.

| Flag | Default | Meaning |
|---|---|---|
| `--quality` | best progressive | Height such as `720` or `1080` (best at or below that height; the lowest available if every format is above it), or an exact quality label from `resolve` |
| `-o`, `--output` | derived from title + quality | Output file path |

```bash
# Best quality, filename derived from the title
pornhubdl download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

# 720p to an explicit path
pornhubdl download "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX" --quality 720 -o video.mp4
```

On success it prints the saved path and size:

```text
saved video.mp4 (104857600 bytes)
```

Behaviour worth knowing:

- Without `-o`, the filename is built from the (sanitized) title
  and quality, e.g. `Example_Video_720p.mp4`, in the working
  directory.
- The file is written to `<output>.part` and renamed into place
  only on success, so failures never leave a truncated file that
  looks complete and never clobber an existing file before the
  new one is ready.
- The same fallback as `/api/stream` applies: if the progressive
  URL is rejected (HTTP 474, a 5xx, or a network failure) and an
  HLS format exists at the chosen quality, the download remuxes
  the HLS playlist through ffmpeg instead — so `ffmpeg` must be
  on your `PATH` for that path. See
  [HLS fallback](API.md#hls-fallback).
- There is no `--format-id` flag; use `--quality`, or `resolve`
  plus your own fetch if you need an exact format.

## Exit behaviour

| Exit code | When |
|---|---|
| `0` | Success (`serve` returns `0` after a clean shutdown) |
| `1` | A handled failure: invalid URL, unknown quality, private/removed/unavailable video, extractor or media-fetch failure, ffmpeg/HLS failure, or invalid configuration. Prints `error: <message>` to stderr |
| `2` | Command-line usage error (unknown flag, missing argument, no subcommand) — standard `argparse` behaviour, with usage on stderr |

Examples:

```bash
$ pornhubdl resolve "https://example.com/not-a-video"
error: only pornhub.com / pornhub.org video page URLs are accepted
$ echo $?
1
```

← Back to the [docs index](README.md)
