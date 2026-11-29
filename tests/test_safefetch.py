# 안전한 HTTP 가져오기: 리디렉션 한 칸마다 주소 검사, 크기 상한, 시간 상한, 포트·인증정보 차단
import time
from unittest.mock import MagicMock, patch

import pytest

from src.netguard import is_public_url
from src.safefetch import BlockedURL, FetchTimeout, TooLarge, safe_get


def _resp(status=200, body=b"ok", headers=None, chunks=None):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.iter_content = lambda chunk_size=65536: iter(chunks if chunks is not None else [body])
    return r


def test_redirect_hops_are_checked_one_by_one_in_strict_mode():
    seq = [_resp(302, headers={"location": "http://169.254.169.254/latest/meta-data"})]
    with patch("src.safefetch.requests.get", side_effect=seq) as g, \
         patch("src.safefetch.is_public_url", side_effect=lambda u, **k: "169.254" not in u):
        with pytest.raises(BlockedURL):
            safe_get("https://example.org/a", strict=True, max_bytes=1000, timeout=5)
    assert g.call_count == 1  # 내부 주소로는 요청을 보내지 않는다


def test_redirects_are_followed_with_a_hop_cap():
    loop = _resp(302, headers={"location": "https://example.org/b"})
    with patch("src.safefetch.requests.get", return_value=loop), patch("src.safefetch.is_public_url", return_value=True):
        with pytest.raises(BlockedURL, match="redirect"):
            safe_get("https://example.org/a", strict=True, max_bytes=1000, timeout=5, max_hops=3)


def test_relative_redirect_is_resolved_and_final_url_returned():
    seq = [_resp(301, headers={"location": "/final"}), _resp(200, b"done")]
    with patch("src.safefetch.requests.get", side_effect=seq), patch("src.safefetch.is_public_url", return_value=True):
        r = safe_get("https://example.org/a", strict=True, max_bytes=1000, timeout=5)
    assert r.url == "https://example.org/final" and r.content == b"done"


def test_body_larger_than_the_cap_is_aborted():
    big = _resp(200, chunks=[b"x" * 600, b"x" * 600])
    with patch("src.safefetch.requests.get", return_value=big), patch("src.safefetch.is_public_url", return_value=True):
        with pytest.raises(TooLarge):
            safe_get("https://example.org/a", strict=True, max_bytes=1000, timeout=5)


def test_content_length_over_the_cap_is_rejected_before_reading():
    r = _resp(200, headers={"content-length": "999999999"})
    with patch("src.safefetch.requests.get", return_value=r), patch("src.safefetch.is_public_url", return_value=True):
        with pytest.raises(TooLarge):
            safe_get("https://example.org/a", strict=True, max_bytes=1000, timeout=5)


def test_slow_drip_body_hits_the_deadline():
    def slow():
        for _ in range(100):
            time.sleep(0.02)
            yield b"x"
    r = _resp(200)
    r.iter_content = lambda chunk_size=65536: slow()
    with patch("src.safefetch.requests.get", return_value=r), patch("src.safefetch.is_public_url", return_value=True):
        with pytest.raises(FetchTimeout):
            safe_get("https://example.org/a", strict=True, max_bytes=10_000, timeout=5, deadline=time.time() + 0.1)


def test_non_strict_mode_does_not_check_hosts_but_still_caps_size():
    big = _resp(200, chunks=[b"x" * 2000])
    with patch("src.safefetch.requests.get", return_value=big):
        with pytest.raises(TooLarge):
            safe_get("http://localhost/a", strict=False, max_bytes=1000, timeout=5)


@pytest.mark.parametrize("url", [
    "http://user:pw@8.8.8.8/x", "http://8.8.8.8@127.0.0.1/", "http://8.8.8.8\\@127.0.0.1/", "http://8.8.8.8:22/x",
    "http://8.8.8.8:6379/", "http://[::ffff:127.0.0.1]/", "http://[::ffff:10.0.0.1]/", "http://[64:ff9b::7f00:1]/",
    "http://0x7f000001/", "http://2130706433/", "http://017700000001/"])
def test_strict_url_check_rejects_credentials_odd_ports_and_encoded_internal_ips(url):
    assert is_public_url(url, strict=True) is False


def test_strict_allows_plain_public_https_and_http():
    assert is_public_url("https://8.8.8.8/x", strict=True) is True
    assert is_public_url("http://8.8.8.8/x", strict=True) is True
