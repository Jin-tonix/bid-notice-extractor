# OCR 모듈 테스트: 입력 정규화, PaddleOCR 3.x 결과 어댑터, IoU 중복 제거, 읽기 순서와 열 구분 (엔진은 가짜)
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from src import ocr
from src.ocr import OcrInputError, OcrLine, dedupe_lines, group_rows, normalize_image, parse_predict, row_text


def _line(text, x0, y0, x1, y1, conf=0.9, page=1):
    return OcrLine(text=text, confidence=conf, bbox=[x0, y0, x1, y1], page_number=page, source_filename="a.png")


# --- 입력 정규화 (We:Review preprocess_for_ocr / safe_ocr 재사용) ---
def test_normalize_unicode_path_bytes_pil_gray_rgba_float(tmp_path):
    p = tmp_path / "한글 경로 이미지.png"
    Image.new("RGB", (40, 20), (255, 0, 0)).save(p)
    assert normalize_image(str(p)).shape == (20, 40, 3)
    assert normalize_image(p.read_bytes()).dtype == np.uint8
    assert normalize_image(Image.new("RGBA", (10, 8))).shape == (8, 10, 3)
    assert normalize_image(np.zeros((6, 7), dtype=np.uint8)).shape == (6, 7, 3)
    assert normalize_image(np.full((5, 5, 3), 300.0)).dtype == np.uint8


def test_normalize_failures_raise_instead_of_returning_a_blank_image(tmp_path):
    with pytest.raises(OcrInputError):
        normalize_image(str(tmp_path / "없는파일.png"))
    with pytest.raises(OcrInputError):
        normalize_image(np.zeros((0, 0, 3), dtype=np.uint8))
    with pytest.raises(OcrInputError):
        normalize_image(object())


# --- PaddleOCR 3.x predict() 어댑터 ---
def _result(texts, scores, boxes):
    return {"rec_texts": texts, "rec_scores": scores, "rec_boxes": np.array(boxes, dtype=np.int16),
            "rec_polys": [np.array([[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]) for b in boxes]}


def test_parse_predict_keeps_text_confidence_bbox_page_and_source():
    r = _result(["공고번호 R26BK01", "", "서류"], [0.98, 0.0, 0.61], [[10, 5, 200, 30], [0, 0, 5, 5], [10, 60, 90, 85]])
    lines = parse_predict([r], page_number=3, source_filename="x.pdf", image_path="BinData/i1.png")
    assert [l.text for l in lines] == ["공고번호 R26BK01", "서류"]  # 빈 텍스트는 버리지만 신뢰도·좌표는 유지
    assert lines[0].confidence == pytest.approx(0.98) and lines[0].bbox == [10, 5, 200, 30]
    assert lines[0].page_number == 3 and lines[0].source_filename == "x.pdf" and lines[0].image_path == "BinData/i1.png"


def test_parse_predict_accepts_json_wrapper_and_polys_only():
    class Res(dict):
        @property
        def json(self):
            return {"res": {"rec_texts": ["가"], "rec_scores": [0.7],
                            "rec_polys": [[[0, 0], [10, 0], [10, 8], [0, 8]]]}}
    lines = parse_predict([Res()], page_number=1, source_filename="a")
    assert lines[0].bbox == [0, 0, 10, 8] and lines[0].text == "가"


def test_low_confidence_lines_are_dropped_only_below_threshold():
    r = _result(["높음", "낮음"], [0.9, 0.1], [[0, 0, 10, 10], [0, 20, 10, 30]])
    assert [l.text for l in parse_predict([r], min_confidence=0.3)] == ["높음"]
    assert len(parse_predict([r], min_confidence=0.0)) == 2


# --- IoU 중복 제거 (We:Review dedupe_by_iou 재사용) ---
def test_dedupe_keeps_higher_confidence_and_compares_same_page_only():
    a, b = _line("같은 글", 0, 0, 100, 20, 0.6), _line("같은 글", 1, 0, 100, 20, 0.9)
    out = dedupe_lines([a, b])
    assert len(out) == 1 and out[0].confidence == 0.9
    other_page = _line("같은 글", 0, 0, 100, 20, 0.6, page=2)
    assert len(dedupe_lines([a, other_page])) == 2


# --- 줄 묶기와 읽기 순서 (We:Review sort_with_line_clustering 아이디어, 열은 합치지 않음) ---
def test_rows_are_ordered_top_to_bottom_and_cells_left_to_right():
    lines = [_line("B", 300, 10, 340, 30), _line("C", 10, 60, 50, 80), _line("A", 10, 12, 50, 32)]
    rows = group_rows(lines)
    assert [[l.text for l in r] for r in rows] == [["A", "B"], ["C"]]


def test_tall_multiline_box_gets_its_own_row():
    lines = [_line("한줄", 10, 10, 100, 30), _line("두줄짜리 박스", 120, 10, 300, 60), _line("옆", 320, 12, 360, 32)]
    rows = group_rows(lines)
    assert len(rows) == 2 and any(l.text == "두줄짜리 박스" and len(r) == 1 for r in rows for l in r)


def test_far_apart_cells_are_separated_not_merged_into_one_sentence():
    row = [_line("품목", 10, 10, 60, 30), _line("수량", 400, 10, 450, 30)]
    assert row_text(row) == "품목 | 수량"
    near = [_line("공고", 10, 10, 60, 30), _line("번호", 66, 10, 116, 30)]
    assert row_text(near) == "공고 번호"


def test_empty_input_gives_no_rows():
    assert group_rows([]) == []


# --- 엔진 선택: PP-OCRv5 한국어를 명시적으로, CPU 기본 ---
def test_paddle_engine_is_configured_explicitly_for_korean_ppocrv5_on_cpu(monkeypatch):
    captured = {}

    class Fake:
        def __init__(self, **kw):
            captured.update(kw)

    monkeypatch.setattr(ocr, "_ENGINE", None)
    monkeypatch.delenv("OCR_DEVICE", raising=False)
    with patch.dict("sys.modules", {"paddleocr": type("m", (), {"PaddleOCR": Fake})}):
        ocr.get_paddle_engine()
    assert captured["ocr_version"] == "PP-OCRv5"
    assert captured["text_detection_model_name"] == "PP-OCRv5_mobile_det"
    assert captured["text_recognition_model_name"] == "korean_PP-OCRv5_mobile_rec"
    assert captured["device"] == "cpu" and captured["use_doc_orientation_classify"] is False
    assert captured["text_recognition_batch_size"] == 1
    monkeypatch.setattr(ocr, "_ENGINE", None)


def test_gpu_is_used_only_when_requested_and_supported(monkeypatch):
    monkeypatch.setenv("OCR_DEVICE", "gpu")
    monkeypatch.setattr(ocr, "_cuda_available", lambda: False)
    assert ocr._device() == "cpu"
    monkeypatch.setattr(ocr, "_cuda_available", lambda: True)
    assert ocr._device() == "gpu"
    monkeypatch.delenv("OCR_DEVICE")
    assert ocr._device() == "cpu"
