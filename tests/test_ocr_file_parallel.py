# 이미지 인식 모델로 OCR 할 때는 한 파일 안의 스캔 페이지·그림도 동시에 읽고, 결과 순서와 상한 규칙은 순서대로 읽을 때와 같다
import io
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest

from src import chunker
from src.ocr import OcrBudget, OcrLine, OcrUnavailable


def _mixed_pdf(tmp_path: Path, name: str, kinds: str) -> Path:
    """kinds 의 글자마다 한 페이지: 'T' 는 글자 페이지, 'S' 는 스캔(이미지) 페이지."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), "white").save(buf, "PNG")
    doc = pymupdf.open()
    for i, k in enumerate(kinds, start=1):
        page = doc.new_page(width=400, height=600)
        if k == "S":
            page.insert_image(page.rect, stream=buf.getvalue())
        else:
            page.insert_text((50, 100), f"본문 페이지 {i} 입찰 참가 자격 요건 설명 문장입니다.")
    p = tmp_path / name
    doc.save(p)
    doc.close()
    return p


def _line(text, page=1):
    return OcrLine(text=text, confidence=0.0, bbox=[0, 0, 1, 1], page_number=page, engine="gateway:m", has_box=False)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.delenv("OCR_FILE_PARALLEL", raising=False)


def test_scanned_pages_of_one_pdf_are_read_concurrently_and_chunks_keep_page_order(tmp_path):
    gate = threading.Barrier(3, timeout=3)  # 세 스캔 페이지가 동시에 들어와야 통과한다

    def fake(img, page_number=1, source_filename="", image_path=None):
        gate.wait()
        return [_line(f"스캔 {page_number}", page_number)]
    with patch("src.chunker.recognize", side_effect=fake):
        out, skipped, unavailable = chunker._pdf_chunks(_mixed_pdf(tmp_path, "a.pdf", "TSSST"), 1, None)
    ids = [c.chunk_id for c in out]
    assert ids == sorted(ids, key=lambda x: int(x.split("page_")[1][:2])) or [c.source.page for c in out] == sorted(c.source.page for c in out)
    assert [c.source.page for c in out] == [1, 2, 3, 4, 5] and skipped == 0 and unavailable == 0
    assert [c.source.file_type for c in out] == ["pdf", "pdf-ocr", "pdf-ocr", "pdf-ocr", "pdf"]


def test_paddle_backend_reads_pages_one_at_a_time(tmp_path, monkeypatch):
    monkeypatch.delenv("OCR_BACKEND")
    active, worst, lock = 0, 0, threading.Lock()

    def fake(img, page_number=1, source_filename="", image_path=None):
        nonlocal active, worst
        with lock:
            active += 1
            worst = max(worst, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return []
    with patch("src.chunker.recognize", side_effect=fake):
        chunker._pdf_chunks(_mixed_pdf(tmp_path, "b.pdf", "SSS"), 1, None)
    assert worst == 1


def test_the_ocr_call_budget_is_spent_in_page_order_even_with_concurrency(tmp_path):
    calls = []

    def fake(img, page_number=1, source_filename="", image_path=None):
        calls.append(page_number)
        return [_line(f"스캔 {page_number}", page_number)]
    with patch("src.chunker.recognize", side_effect=fake):
        out, skipped, unavailable = chunker._pdf_chunks(_mixed_pdf(tmp_path, "c.pdf", "SSSS"), 1, None,
                                                        budget=OcrBudget(2, time.time() + 60))
    assert sorted(calls) == [1, 2] and unavailable == 2 and [c.source.page for c in out] == [1, 2]


def test_one_failing_page_keeps_the_other_pages(tmp_path):
    def fake(img, page_number=1, source_filename="", image_path=None):
        if page_number == 2:
            raise RuntimeError("boom")
        if page_number == 3:
            raise OcrUnavailable("rate limited")
        return [_line(f"스캔 {page_number}", page_number)]
    with patch("src.chunker.recognize", side_effect=fake):
        out, skipped, unavailable = chunker._pdf_chunks(_mixed_pdf(tmp_path, "d.pdf", "SSSS"), 1, None)
    assert [c.source.page for c in out] == [1, 4] and unavailable == 1


@pytest.mark.parametrize("backend,env_dpi,expected", [("gateway", None, 150), (None, None, 200), ("gateway", "100", 100), (None, "120", 120)])
def test_render_resolution_depends_on_the_backend_unless_overridden(tmp_path, monkeypatch, backend, env_dpi, expected):
    if backend is None:
        monkeypatch.delenv("OCR_BACKEND")
    if env_dpi:
        monkeypatch.setenv("OCR_PDF_DPI", env_dpi)
    else:
        monkeypatch.delenv("OCR_PDF_DPI", raising=False)
    seen = []
    real = pymupdf.Page.get_pixmap

    def spy(self, *a, **k):
        seen.append(k.get("dpi"))
        return real(self, *a, **k)
    with patch.object(pymupdf.Page, "get_pixmap", spy), patch("src.chunker.recognize", return_value=[]):
        chunker._pdf_chunks(_mixed_pdf(tmp_path, "e.pdf", "S"), 1, None)
    assert seen == [expected]


def test_images_inside_one_hwpx_are_read_concurrently_in_their_original_order(tmp_path):
    gate = threading.Barrier(3, timeout=3)

    def fake(data, source_filename="", image_path=None, **k):
        gate.wait()
        return [_line(f"그림 {image_path}")]
    imgs = [(f"BinData/image{i}.png", b"x") for i in (1, 2, 3)]
    with patch("src.chunker.parse_hwpx", return_value=["본문 입찰 참가 자격 요건 설명 문장입니다 가나다라마바사"]), \
         patch("src.chunker.hwpx_images", return_value=imgs), patch("src.chunker.recognize", side_effect=fake):
        chunks, unavailable = chunker._hwpx_chunks(tmp_path / "x.hwpx", 1, None)
    assert [c.chunk_id for c in chunks][1:] == ["doc_01_img_01_001", "doc_01_img_02_001", "doc_01_img_03_001"]
    assert [c.source.image_path for c in chunks][1:] == [n for n, _ in imgs] and unavailable == 0


def test_hwpx_budget_and_failures_behave_as_before(tmp_path):
    def fake(data, source_filename="", image_path=None, **k):
        if image_path.endswith("image2.png"):
            raise RuntimeError("boom")
        return [_line(image_path)]
    imgs = [(f"BinData/image{i}.png", b"x") for i in (1, 2, 3, 4)]
    with patch("src.chunker.parse_hwpx", return_value=[]), patch("src.chunker.hwpx_images", return_value=imgs), \
         patch("src.chunker.recognize", side_effect=fake):
        chunks, unavailable = chunker._hwpx_chunks(tmp_path / "x.hwpx", 1, None, budget=OcrBudget(3, time.time() + 60))
    assert [c.source.image_path for c in chunks] == ["BinData/image1.png", "BinData/image3.png"] and unavailable == 1


def test_expired_checks_deadline_at_call_time():
    # 호출 수를 미리 잡아도 시간 상한은 실제 호출 직전에 다시 본다
    import time
    from src.chunker import _expired
    from src.ocr import OcrBudget
    assert _expired(None) is False
    assert _expired(OcrBudget(5, time.time() + 60)) is False
    assert _expired(OcrBudget(5, time.time() - 1)) is True
