# 사용자에게 보여 줄 문제(Issue): 지원하지 않는 형식, 확장자 불일치, 다운로드 실패, 수집 실패
from pathlib import Path
from unittest.mock import patch

import pytest

import src.pipeline as P
from src.chunker import parse_file
from src.collector.models import CollectResult, Issue, NoticePage
from src.downloader import DownloadResult


def test_unsupported_format_is_reported_with_name_and_reason(tmp_path):
    f = tmp_path / "견적.exe"
    f.write_bytes(b"MZ....")
    chunks, issue = parse_file(f, 1)
    assert chunks == [] and issue.kind == "unsupported_format" and issue.subject == "견적.exe" and ".exe" in issue.message


def test_extension_mismatch_is_reported(tmp_path):
    f = tmp_path / "공고.pdf"
    f.write_bytes(b"PK\x03\x04 not a pdf at all")
    chunks, issue = parse_file(f, 1)
    assert issue.kind == "extension_mismatch" and "zip" in issue.message and chunks == []


def test_parse_failure_gives_reason_not_silence(tmp_path):
    f = tmp_path / "깨진.hwp"
    f.write_bytes(b"\xd0\xcf\x11\xe0 broken")
    chunks, issue = parse_file(f, 1)
    assert chunks == [] and issue.kind == "parse_failed" and issue.subject == "깨진.hwp" and issue.message


def test_collect_chunks_surfaces_download_and_parse_issues(tmp_path):
    bad = tmp_path / "a.exe"
    bad.write_bytes(b"MZ")
    results = [DownloadResult(name="x.pdf", error="HTTP 403", kind="access_blocked"),
               DownloadResult(name="a.exe", path=bad)]
    issues: list[Issue] = []
    chunks, names = P.collect_chunks(NoticePage(), tmp_path, [], results, issues)
    kinds = {(i.stage, i.kind, i.subject) for i in issues}
    assert ("download", "access_blocked", "x.pdf") in kinds and ("parse", "unsupported_format", "a.exe") in kinds
    assert chunks == []


def test_pipeline_raises_with_user_readable_issues_when_collection_fails():
    fail = CollectResult(issues=[Issue(stage="fetch", kind="login_required", subject="http://x", message="로그인이 필요한 페이지입니다")])
    with patch("src.pipeline.collect_notice", return_value=fail):
        with pytest.raises(P.CollectionError) as e:
            P.run_pipeline("http://x", "A")
    assert e.value.issues[0].kind == "login_required"


def test_pipeline_result_carries_issues():
    page = NoticePage(title="t", attachments=[])
    ok = CollectResult(page=page, adapter="generic",
                       issues=[Issue(stage="fetch", kind="no_attachments_found", subject="u", message="m")])
    from src.llm_extractor import LLMStats
    from src.schemas import ExtractionResult
    with patch("src.pipeline.collect_notice", return_value=ok), \
         patch("src.pipeline.collect_chunks", return_value=([], [])), \
         patch("src.pipeline.extract_per_chunk", return_value=(ExtractionResult(), LLMStats())):
        r = P.run_pipeline("http://x", "A")
    assert [i.kind for i in r.issues] == ["no_attachments_found"] and r.adapter == "generic"


def test_large_scanned_pdf_ocr_is_capped_and_reported(tmp_path, monkeypatch):
    import pymupdf
    doc = pymupdf.open()
    for _ in range(5):
        pg = doc.new_page()
        pg.insert_image(pg.rect, stream=_png_bytes_early())  # 글자 없이 이미지로만 채운 스캔 페이지 5장
    f = tmp_path / "scan.pdf"
    doc.save(f)
    monkeypatch.setattr("src.chunker.MAX_OCR_PAGES", 2)
    calls = []
    monkeypatch.setattr("src.chunker._ocr_pdf_page", lambda page, page_no, name: calls.append(1) or [])
    chunks, issue = parse_file(f, 1)
    assert len(calls) == 2 and issue is not None and issue.kind == "ocr_truncated"


def _png_bytes_early():
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), (180, 180, 180)).save(buf, "PNG")
    return buf.getvalue()


def _png_bytes(w=300, h=300):
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 200, 200)).save(buf, "PNG")
    return buf.getvalue()


def test_scan_detection_uses_text_layer_and_image_coverage(tmp_path):
    import pymupdf

    from src.chunker import is_scanned_page
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "이 페이지에는 충분히 긴 텍스트 레이어가 있습니다 입찰참가자격 안내문입니다.")
    assert is_scanned_page(page, page.get_text()) is False  # 텍스트 레이어가 충분하면 스캔이 아니다
    page = doc.new_page()
    page.insert_image(page.rect, stream=_png_bytes())  # 페이지 전체를 덮는 이미지, 글자 없음
    assert is_scanned_page(page, page.get_text()) is True
    page = doc.new_page()
    assert is_scanned_page(page, page.get_text()) is False  # 빈 페이지는 OCR 하지 않는다
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(10, 10, 40, 40), stream=_png_bytes(20, 20))  # 작은 로고만
    assert is_scanned_page(page, page.get_text()) is False  # 작은 이미지만 있는 페이지는 스캔이 아니다


def test_ocr_chunks_keep_confidence_bbox_page_and_source(tmp_path):
    import pymupdf
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=_png_bytes())
    f = tmp_path / "스캔.pdf"
    doc.save(f)
    chunks, issue = parse_file(f, 7)
    assert issue is None and chunks
    c = chunks[0]
    assert c.source.file_type == "pdf-ocr" and c.source.page == 1 and c.source.filename == "스캔.pdf"
    assert c.source.ocr_confidence and 0.9 <= c.source.ocr_confidence <= 0.95 and c.source.bbox
    assert c.ocr_lines and {"text", "confidence", "bbox", "page_number", "source_filename"} <= set(c.ocr_lines[0])
    assert "R26BK01834757" in c.text and c.chunk_id.startswith("doc_07_page_01_")


def test_hwpx_image_ocr_is_a_separate_chunk_with_inner_path(tmp_path):
    import zipfile
    f = tmp_path / "자료.hwpx"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("Contents/section0.xml", '<root xmlns:hp="x"><hp:p><hp:run><hp:t>본문 문단입니다 입찰 참가 안내</hp:t></hp:run></hp:p></root>')
        z.writestr("BinData/image1.png", _png_bytes())
    chunks, issue = parse_file(f, 3)
    body = [c for c in chunks if c.source.file_type == "hwpx"]
    imgs = [c for c in chunks if c.source.file_type == "hwpx-image-ocr"]
    assert body and imgs and "OCR" not in body[0].text  # XML 본문에 OCR 결과를 이어 붙이지 않는다
    assert imgs[0].source.image_path == "BinData/image1.png" and imgs[0].source.filename == "자료.hwpx"
    assert imgs[0].chunk_id.startswith("doc_03_img_01_")


def test_image_file_ocr_chunk_has_source_filename_and_lines(tmp_path):
    f = tmp_path / "견적.png"
    f.write_bytes(_png_bytes())
    chunks, issue = parse_file(f, 2)
    assert chunks and chunks[0].source.file_type == "image-ocr" and chunks[0].ocr_lines[0]["source_filename"] == "견적.png"
