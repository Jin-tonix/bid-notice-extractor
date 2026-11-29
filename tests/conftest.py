# 단위 테스트에서는 무거운 PaddleOCR 대신 가짜 OCR 을 쓴다(RUN_REAL_OCR=1 이면 실제 엔진). 가짜 결과는 어디에도 실제 결과로 쓰지 않는다.
import os

import pytest

from src.ocr import OcrLine


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch):
    if os.environ.get("RUN_REAL_OCR") == "1":
        return

    def fake(img, page_number=1, source_filename="", image_path=None, engine=None):
        return [OcrLine(text="가짜 OCR 첫째 줄", confidence=0.95, bbox=[10, 10, 300, 40], page_number=page_number,
                        source_filename=source_filename, image_path=image_path),
                OcrLine(text="둘째 줄 R26BK01834757", confidence=0.9, bbox=[10, 60, 400, 90], page_number=page_number,
                        source_filename=source_filename, image_path=image_path)]
    monkeypatch.setattr("src.chunker.recognize", fake)
