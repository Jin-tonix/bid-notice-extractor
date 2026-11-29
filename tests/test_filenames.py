# 첨부 파일 이름·형식: Content-Disposition 파일명, 한글 깨짐 복구, 확장자 없는 다운로드 URL
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from src.collector.filenames import filename_from_headers, infer_suffix
from src.collector.models import AttachmentLink
from src.downloader import download_all


def test_rfc5987_utf8_filename():
    h = {"content-disposition": "attachment; filename*=UTF-8''" + quote("공고문 최종.pdf")}
    assert filename_from_headers(h) == "공고문 최종.pdf"


def test_plain_quoted_filename_and_mojibake_recovery():
    assert filename_from_headers({"content-disposition": 'attachment; filename="notice.hwp"'}) == "notice.hwp"
    raw = "견적요청서.xlsx".encode("utf-8").decode("latin-1")  # 서버가 UTF-8 바이트를 latin-1 로 보낸 경우
    assert filename_from_headers({"content-disposition": f'attachment; filename="{raw}"'}) == "견적요청서.xlsx"


def test_no_header_returns_none_and_path_traversal_is_stripped():
    assert filename_from_headers({}) is None
    assert filename_from_headers({"content-disposition": 'attachment; filename="../../evil.pdf"'}) == "evil.pdf"


def test_infer_suffix_from_content():
    assert infer_suffix(b"%PDF-1.7 ...") == ".pdf"
    assert infer_suffix(b"\x89PNG....") == ".png"
    assert infer_suffix(b"PK\x03\x04....") == ".zip"
    assert infer_suffix(b"hello") is None


def _resp(body: bytes, disp: str | None = None):
    r = MagicMock()
    r.status_code = 200
    r.headers = {"content-type": "application/octet-stream", **({"content-disposition": disp} if disp else {})}
    r.content = body
    return r


def test_download_without_extension_uses_header_name_then_content(tmp_path):
    link = AttachmentLink(name="download.do", url="http://x/cmmn/download.do?idx=1")
    with patch("src.downloader.requests.get", return_value=_resp(b"%PDF-1.4 x", "attachment; filename=\"입찰공고.pdf\"")):
        res = download_all([link], tmp_path / "a")
    assert res[0].path is not None and res[0].path.name == "입찰공고.pdf"
    with patch("src.downloader.requests.get", return_value=_resp(b"%PDF-1.4 x")):
        res2 = download_all([link], tmp_path / "b")
    assert res2[0].path is not None and res2[0].path.suffix == ".pdf"


def test_unknown_content_without_extension_is_reported_not_guessed(tmp_path):
    link = AttachmentLink(name="download.do", url="http://x/d?id=2")
    with patch("src.downloader.requests.get", return_value=_resp(b"\x00\x01\x02 binary")):
        res = download_all([link], tmp_path)
    assert res[0].path is None and res[0].kind == "invalid_content"
