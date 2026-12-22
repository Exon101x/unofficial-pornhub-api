# Embed: using the API from other apps

Copy-paste examples for calling a running instance from curl,
JavaScript, Python, and an HTML `<video>` element. The full
contract — parameters, response shape, error codes — is in
[API.md](API.md); responsible-use rules are in
[CAUTION.md](CAUTION.md).

The examples assume the API at `http://localhost:8000` and, where
auth is enabled, an API key sent as the `X-API-Key` header. Drop
the header if your instance has no `API_KEY` set (localhost
only — see [CAUTION.md](CAUTION.md)).

Two ways to get media, pick per use case:

- **`/api/resolve`** returns metadata plus direct signed CDN
  links per quality. Cheap for your server, but links expire,
  are IP-bound (see the [HLS fallback](API.md#hls-fallback)),
  and must be fetched with the format's `http_headers`.
- **`/api/stream`** pipes the bytes through your server with
  `Range` support, so players can seek and downloads can resume.
  Costs your bandwidth; bounded by the
  [stream caps](API.md#stream-caps).

## curl

```bash
PAGE="https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

# Resolve to metadata + format links
curl -H 'X-API-Key: your-api-key' \
  "http://localhost:8000/api/resolve?url=$PAGE"

# Same via POST with a JSON body
curl -X POST http://localhost:8000/api/resolve \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: your-api-key' \
  -d "{\"url\": \"$PAGE\"}"

# Stream / play at 720p through the server
curl -H 'X-API-Key: your-api-key' \
  "http://localhost:8000/api/stream?url=$PAGE&quality=720" -o video.mp4

# Resumable download at 1080p (Range; progressive path)
curl -C - -H 'X-API-Key: your-api-key' \
  "http://localhost:8000/api/stream?url=$PAGE&quality=1080&download=1" -o video.mp4
```

Errors come back as `{"error": {"code": ..., "message": ...}}`
with the status codes listed in [API.md](API.md#errors).

## JavaScript (`fetch`)

```js
const API = "http://localhost:8000";
const KEY = "your-api-key";
const page = "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX";

async function resolve(pageUrl) {
  const res = await fetch(
    `${API}/api/resolve?url=${encodeURIComponent(pageUrl)}`,
    { headers: { "X-API-Key": KEY } },
  );
  const data = await res.json();
  if (!res.ok) throw new Error(data.error?.message || res.status);
  return data; // { id, title, duration, formats: [...] }
}

const info = await resolve(page);
console.log(info.title, info.formats.map((f) => f.quality));

// Build a stream URL for a <video> element or a download link.
// <video src> cannot send headers, so the key goes in the query
// string — accepted ONLY on /api/stream.
const streamUrl =
  `${API}/api/stream?url=${encodeURIComponent(page)}` +
  `&quality=720&api_key=${encodeURIComponent(KEY)}`;
```

> [!WARNING]
> There is no CORS middleware: a browser page on a different
> origin cannot `fetch` the API. Call it from the same origin
> (like the bundled UI), from your backend, or put your own
> proxy in front. Never ship a real `API_KEY` in public
> front-end code — anyone who can view the page can extract and
> reuse it.

## Python (`httpx`)

```python
import httpx

API = "http://localhost:8000"
HEADERS = {"X-API-Key": "your-api-key"}
PAGE = "https://www.pornhub.com/view_video.php?viewkey=phXXXXXXXXX"

# Resolve
with httpx.Client(base_url=API, headers=HEADERS, timeout=60) as client:
    info = client.get("/api/resolve", params={"url": PAGE}).raise_for_status().json()
    print(info["title"], [f["quality"] for f in info["formats"]])

    # Stream through the server to a file, chunk by chunk
    with client.stream(
        "GET", "/api/stream", params={"url": PAGE, "quality": 720, "download": 1}
    ) as response:
        response.raise_for_status()
        with open("video.mp4", "wb") as fh:
            for chunk in response.iter_bytes():
                fh.write(chunk)
```

To fetch a direct CDN link from a resolve response instead, send
the format's `http_headers` with it — and expect the link to
expire and possibly be IP-bound:

```python
fmt = next(f for f in info["formats"] if f["quality"] == "720p" and f["protocol"] == "https")
with httpx.stream("GET", fmt["url"], headers=fmt["http_headers"], follow_redirects=True) as r:
    r.raise_for_status()
    ...
```

If that direct fetch is rejected (HTTP 474), fall back to
`/api/stream`, which handles the HLS remux for you.

## HTML `<video>`

Point the player at `/api/stream`. A `<video>` element cannot
send an `X-API-Key` header, which is exactly why `/api/stream`
— and only `/api/stream` — also accepts `?api_key=`:

```html
<video controls preload="metadata"
       src="http://localhost:8000/api/stream?url=https%3A%2F%2Fwww.pornhub.com%2Fview_video.php%3Fviewkey%3DphXXXXXXXXX&amp;quality=720&amp;api_key=your-api-key">
</video>
```

Caveats:

- **Query-key exposure.** URLs end up in browser history, proxy
  logs, and referrers. The server redacts `api_key` from its own
  access logs, but anything else in the path may not. Prefer a
  same-origin page that keeps the key server-side, or a
  short-lived/rotated key, and never use the query key on other
  endpoints — it is rejected there (header required).
- **Seeking** works on the progressive path (`Range` is
  forwarded). On the [HLS fallback](API.md#hls-fallback) path
  `Range` is ignored and the response is always `200`, so the
  player may not be able to seek.
- **Download links** are the same URL plus `&download=1`, which
  sends `Content-Disposition: attachment`.

## Quality and format selection

On `/api/stream` (and the CLI's `--quality`):

- `quality=720` (or `720p`) picks the best progressive format at
  or below that height; if every format is above it, the lowest
  available is used. Omitting `quality` picks the best
  progressive format.
- An exact quality label from `/api/resolve` also works.
  Anything else is a `400 invalid_quality` — it never silently
  returns the best format.
- `format_id=<id>` picks the exact format from `/api/resolve`
  and wins over `quality`; an unknown id is
  `404 format_not_found`. Requesting an HLS format id
  (`protocol: "m3u8_native"`) goes straight to the ffmpeg remux
  path, with no `Range` support.

```bash
# Exact format instead of a quality height
curl -H 'X-API-Key: your-api-key' \
  "http://localhost:8000/api/stream?url=<page-url>&format_id=720" -o video.mp4
```

← Back to the [docs index](README.md)
