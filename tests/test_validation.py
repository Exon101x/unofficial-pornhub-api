import pytest

from pornhubdl.validation import InvalidUrlError, validate_media_url, validate_video_url


@pytest.mark.parametrize(
    "url",
    [
        "https://www.pornhub.com/view_video.php?viewkey=ph123abc456",
        "https://pornhub.com/view_video.php?viewkey=ph123abc456",
        "https://de.pornhub.com/view_video.php?viewkey=ph123abc456&utm=x",
        "http://rt.pornhub.com/view_video.php?viewkey=abc12345",
        "https://www.pornhub.org/view_video.php?viewkey=66e9577704b2b",
    ],
)
def test_accepts_video_pages(url: str) -> None:
    assert validate_video_url(url).startswith(
        "https://www.pornhub.com/view_video.php?viewkey="
    )


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "ftp://www.pornhub.com/view_video.php?viewkey=ph123abc456",
        "https://example.com/view_video.php?viewkey=ph123abc456",
        "https://pornhub.com.evil.com/view_video.php?viewkey=ph123abc456",
        "https://evilpornhub.com/view_video.php?viewkey=ph123abc456",
        "https://www.pornhub.com/",
        "https://www.pornhub.com/video/search?search=x",
        "https://www.pornhub.com/view_video.php",
        "https://www.pornhub.com/view_video.php?viewkey=",
        "https://user:pass@www.pornhub.com/view_video.php?viewkey=ph123abc456",
        "https://169.254.169.254/view_video.php?viewkey=ph123abc456",
    ],
)
def test_rejects_other_urls(url: str) -> None:
    with pytest.raises(InvalidUrlError):
        validate_video_url(url)


def test_media_url_guard() -> None:
    assert validate_media_url("https://ev.phncdn.com/v.mp4")
    for bad in (
        "http://ev.phncdn.com/v.mp4",
        "https://169.254.169.254/latest/meta-data",
        "https://example.com/v.mp4",
        "https://phncdn.com.evil.com/v.mp4",
    ):
        with pytest.raises(InvalidUrlError):
            validate_media_url(bad)
