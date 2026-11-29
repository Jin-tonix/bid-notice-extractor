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
        doc.new_page()  # 글자가 없는 스캔 페이지 5장
    f = tmp_path / "scan.pdf"
    doc.save(f)
    monkeypatch.setattr("src.chunker.MAX_OCR_PAGES", 2)
    calls = []
    monkeypatch.setattr("src.chunker._ocr_pdf_page", lambda page: calls.append(1) or "")
    chunks, issue = parse_file(f, 1)
    assert len(calls) == 2 and issue is not None and issue.kind in ("ocr_truncated", "no_text")
    assert "ocr_truncated" == issue.kind


def test_page_body_is_analysed_even_without_attachments():
    from src.collector.models import NoticePage
    from src.pipeline import page_chunks
    page = NoticePage(title="t", body_text="입찰참가자격 안내 " * 80)
    chunks = page_chunks(page, "https://site.test/n/1")
    assert chunks and all(c.source.file_type == "html" and c.source.filename.startswith("site.test") for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert page_chunks(NoticePage(title="t", body_text="짧음"), "https://site.test/n/1") == []
