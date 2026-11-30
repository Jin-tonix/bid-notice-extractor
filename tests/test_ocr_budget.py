# OCR 호출 수·시간 상한, 페이지 렌더링 오류 격리, 병렬 설정 보호, PaddleOCR 기본 출력 불변
import io
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest

from src import chunker
from src import pipeline as P
from src.collector.models import NoticePage
from src.downloader import DownloadResult
from src.ocr import OcrBudget, OcrLine, OcrUnavailable


def _scanned_pdf(tmp_path: Path, name: str, pages: int = 1) -> Path:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), "white").save(buf, "PNG")
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=400, height=600)
        page.insert_image(page.rect, stream=buf.getvalue())
    p = tmp_path / name
    doc.save(p)
    doc.close()
    return p


def test_budget_counts_calls_and_expires_by_time():
    b = OcrBudget(max_calls=2, deadline=time.time() + 60)
    assert b.take() and b.take() and not b.take()
    assert not OcrBudget(max_calls=5, deadline=time.time() - 1).take()


def test_pdf_pages_beyond_the_budget_are_reported_as_unavailable_with_the_reason(tmp_path):
    calls = []
    with patch("src.chunker.recognize", side_effect=lambda *a, **k: calls.append(1) or []):
        _, skipped, unavailable = chunker._pdf_chunks(_scanned_pdf(tmp_path, "a.pdf", pages=4), 1, None,
                                                      budget=OcrBudget(max_calls=2, deadline=time.time() + 60))
    assert len(calls) == 2 and unavailable == 2 and skipped == 0


def test_a_page_that_fails_to_render_does_not_discard_the_other_pages(tmp_path):
    real = pymupdf.Page.get_pixmap
    n = {"i": 0}

    def flaky(self, *a, **k):
        n["i"] += 1
        if n["i"] == 1:
            raise RuntimeError("render boom")
        return real(self, *a, **k)
    calls = []
    with patch.object(pymupdf.Page, "get_pixmap", flaky), patch("src.chunker.recognize", side_effect=lambda *a, **k: calls.append(1) or []):
        out, skipped, unavailable = chunker._pdf_chunks(_scanned_pdf(tmp_path, "b.pdf", pages=3), 1, None)
    assert len(calls) == 2  # 첫 페이지만 실패하고 나머지 두 페이지는 읽는다


def test_parse_parallel_is_ignored_for_paddle_and_bad_values_fall_back(tmp_path, monkeypatch):
    f = tmp_path / "f.pdf"
    f.write_bytes(b"%PDF-1.4")
    results = [DownloadResult(name="f.pdf", path=f), DownloadResult(name="g.pdf", path=f)]
    page = NoticePage(title="t", body_text="")
    active, worst, lock = 0, 0, threading.Lock()

    def parse(path, idx, archive=None, **kw):
        nonlocal active, worst
        with lock:
            active += 1
            worst = max(worst, active)
        time.sleep(0.1)
        with lock:
            active -= 1
        return [], None
    monkeypatch.delenv("OCR_BACKEND", raising=False)
    monkeypatch.setenv("PARSE_PARALLEL", "4")  # PaddleOCR 엔진은 동시에 쓰지 않는다
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(page, tmp_path, [], results, [])
    assert worst == 1
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.setenv("PARSE_PARALLEL", "auto")  # 잘못된 값은 기본값으로
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(page, tmp_path, [], results, [])


def test_gateway_backend_passes_a_budget_to_parse_file_and_paddle_does_not(tmp_path, monkeypatch):
    f = tmp_path / "f.pdf"
    f.write_bytes(b"%PDF-1.4")
    seen = []

    def parse(path, idx, archive=None, **kw):
        seen.append(kw.get("budget"))
        return [], None
    page, res = NoticePage(title="t", body_text=""), [DownloadResult(name="f.pdf", path=f)]
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(page, tmp_path, [], res, [])
    monkeypatch.delenv("OCR_BACKEND")
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(page, tmp_path, [], res, [])
    assert isinstance(seen[0], OcrBudget) and seen[1] is None


def test_paddle_ocr_lines_keep_their_old_shape_in_chunks():
    lines = [OcrLine(text="가", confidence=0.9, bbox=[0, 0, 10, 10]), OcrLine(text="나", confidence=0.8, bbox=[0, 20, 10, 30])]
    chunk = chunker._ocr_chunks(lines, Path("x.png"), 1, "image-ocr", None, "ocr")[0]
    assert all("has_box" not in ln and "engine" not in ln for ln in chunk.ocr_lines)
    assert chunk.source.ocr_confidence == pytest.approx(0.85) and chunk.source.ocr_engine is None
