# PyMuPDF 는 여러 스레드에서 동시에 쓰면 안전하지 않다. 파일을 동시에 읽어도 PyMuPDF 작업은 한 번에 하나만, OCR 호출은 잠금 밖에서 한다
import io
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pymupdf

from src import chunker


def _scanned_pdf(tmp_path: Path, name: str) -> Path:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), "white").save(buf, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=600)
    page.insert_image(page.rect, stream=buf.getvalue())  # 글자층 없이 이미지가 페이지를 덮는다 = 스캔 페이지
    p = tmp_path / name
    doc.save(p)
    doc.close()
    return p


def test_ocr_call_runs_outside_the_pymupdf_lock(tmp_path):
    seen = []

    def fake_recognize(img, page_number=1, source_filename="", image_path=None):
        got = chunker._MUPDF_LOCK.acquire(blocking=False)  # 잠금이 걸려 있으면 얻을 수 없다
        if got:
            chunker._MUPDF_LOCK.release()
        seen.append(got)
        return []
    with patch("src.chunker.recognize", side_effect=fake_recognize):
        chunker._pdf_chunks(_scanned_pdf(tmp_path, "a.pdf"), 1, None)
    assert seen == [True]


def test_pymupdf_work_of_threads_never_overlaps(tmp_path):
    active, worst, lock = 0, 0, threading.Lock()
    orig = pymupdf.Page.get_text

    def slow(self, *a, **k):
        nonlocal active, worst
        with lock:
            active += 1
            worst = max(worst, active)
        time.sleep(0.05)
        try:
            return orig(self, *a, **k)
        finally:
            with lock:
                active -= 1
    files = [_scanned_pdf(tmp_path, f"{i}.pdf") for i in range(4)]
    with patch.object(pymupdf.Page, "get_text", slow), patch("src.chunker.recognize", return_value=[]):
        ts = [threading.Thread(target=chunker._pdf_chunks, args=(f, i, None)) for i, f in enumerate(files)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    assert worst == 1
