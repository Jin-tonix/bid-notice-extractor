# 공고 페이지 수집·첨부 다운로드 테스트
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.downloader import download_all
from src.collector.bluejodal import BlueJodalAdapter
from src.collector.models import AttachmentLink

FIXTURE = Path(__file__).parent / "fixtures" / "notice_2826322.html"


def test_parse_fixture_metadata_and_links():
    page = BlueJodalAdapter().parse(FIXTURE.read_text(encoding="utf-8"), "https://bluejodal.kr/notices/2826322")
    assert "10월 전산기기 공동구매" in page.title
    assert page.notice_no.startswith("R26BK01834757")
    assert page.agency == "한국해양과학기술원"
    assert len(page.attachments) == 4
    assert sorted(a.name.rsplit(".", 1)[1] for a in page.attachments) == ["pdf", "xlsx", "zip", "zip"]


def _resp(ctype: str, body: bytes = b"x"):
    r = MagicMock()
    r.status_code = 200
    r.headers = {"content-type": ctype}
    r.content = body
    return r


def test_html_response_is_error_not_file(tmp_path):
    link = AttachmentLink(name="a.pdf", url="http://x/a")
    with patch("src.downloader.requests.get", return_value=_resp("text/html; charset=utf-8")):
        res = download_all([link], tmp_path)
    assert res[0].path is None and res[0].error


def test_ok_response_saved_and_cached(tmp_path):
    link = AttachmentLink(name="a.pdf", url="http://x/a")
    with patch("src.downloader.requests.get", return_value=_resp("application/pdf", b"%PDF")) as g:
        res = download_all([link], tmp_path)
        again = download_all([link], tmp_path)
    assert res[0].path and res[0].path.read_bytes() == b"%PDF"
    assert again[0].path == res[0].path and g.call_count == 1
