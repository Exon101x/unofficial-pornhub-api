from fastapi.testclient import TestClient

from pornhubdl.extractor import ExtractorError, VideoNotFoundError
from pornhubdl.main import create_app
from pornhubdl.config import Settings
from tests.conftest import MEDIA_BYTES, PAGE_URL, FakeExtractor, FakeMediaFetcher, make_client


def test_health(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_index_ui(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    assert "viewkey" in res.text


def test_resolve_get(client: TestClient) -> None:
    res = client.get("/api/resolve", params={"url": PAGE_URL})
    assert res.status_code == 200
    data = res.json()
    assert data["title"] == "Example Video"
    assert data["duration"] == 612
    assert data["thumbnail"].endswith("thumb.jpg")
    qualities = [f["quality"] for f in data["formats"]]
    assert qualities == ["360p", "720p"]
    assert data["formats"][1]["url"].startswith("https://ev.phncdn.com/")


def test_resolve_post(client: TestClient) -> None:
    res = client.post("/api/resolve", json={"url": PAGE_URL})
    assert res.status_code == 200
    assert res.json()["id"] == "ph123abc456"


def test_resolve_rejects_bad_url(client: TestClient) -> None:
    res = client.get("/api/resolve", params={"url": "https://example.com/x"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_url"


def _client_with_extractor(extractor) -> TestClient:
    app = create_app(
        settings=Settings(cache_ttl_seconds=0),
        extractor=extractor,
        media_fetcher=FakeMediaFetcher(),
    )
    return TestClient(app)


def test_resolve_unavailable_video_is_404() -> None:
    class Gone:
        async def extract(self, url):
            raise VideoNotFoundError("video is private")

    res = _client_with_extractor(Gone()).get(
        "/api/resolve", params={"url": PAGE_URL}
    )
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "video_unavailable"


def test_resolve_extractor_failure_is_502() -> None:
    class Broken:
        async def extract(self, url):
            raise ExtractorError("boom")

    res = _client_with_extractor(Broken()).get(
        "/api/resolve", params={"url": PAGE_URL}
    )
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "extractor_failed"


def test_auth_required_when_api_key_set() -> None:
    client = make_client(api_keys=("secret-key",))
    assert client.get("/api/resolve", params={"url": PAGE_URL}).status_code == 401
    wrong = client.get(
        "/api/resolve", params={"url": PAGE_URL}, headers={"X-API-Key": "nope"}
    )
    assert wrong.status_code == 401
    ok = client.get(
        "/api/resolve",
        params={"url": PAGE_URL},
        headers={"X-API-Key": "secret-key"},
    )
    assert ok.status_code == 200
    # Health stays public.
    assert client.get("/health").status_code == 200


def test_rate_limit() -> None:
    client = make_client(rate_limit_per_minute=2)
    assert client.get("/api/resolve", params={"url": PAGE_URL}).status_code == 200
    assert client.get("/api/resolve", params={"url": PAGE_URL}).status_code == 200
    res = client.get("/api/resolve", params={"url": PAGE_URL})
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "rate_limited"
    assert int(res.headers["retry-after"]) >= 1


def test_stream_full(client: TestClient) -> None:
    res = client.get("/api/stream", params={"url": PAGE_URL, "quality": "720"})
    assert res.status_code == 200
    assert res.content == MEDIA_BYTES
    assert res.headers["accept-ranges"] == "bytes"
    assert res.headers["content-type"] == "video/mp4"
    assert 'filename="Example_Video_720p.mp4"' in res.headers["content-disposition"]
    assert res.headers["content-disposition"].startswith("inline")


def test_stream_range(client: TestClient) -> None:
    res = client.get(
        "/api/stream",
        params={"url": PAGE_URL, "format_id": "720"},
        headers={"Range": "bytes=10-19"},
    )
    assert res.status_code == 206
    assert res.content == MEDIA_BYTES[10:20]
    assert res.headers["content-range"] == f"bytes 10-19/{len(MEDIA_BYTES)}"
    assert res.headers["content-length"] == "10"


def test_stream_download_disposition(client: TestClient) -> None:
    res = client.get(
        "/api/stream", params={"url": PAGE_URL, "quality": "360", "download": 1}
    )
    assert res.status_code == 200
    assert res.headers["content-disposition"].startswith("attachment")
    assert "360p" in res.headers["content-disposition"]


def test_stream_unknown_format_is_404(client: TestClient) -> None:
    res = client.get(
        "/api/stream", params={"url": PAGE_URL, "format_id": "nope"}
    )
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "format_not_found"


def test_stream_rejects_non_pornhub_page(client: TestClient) -> None:
    res = client.get("/api/stream", params={"url": "https://example.com/v.mp4"})
    assert res.status_code == 400
