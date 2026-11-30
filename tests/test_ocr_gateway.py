# 웹 배포용 OCR: PaddleOCR 를 올릴 수 없는 환경에서는 AI Gateway 의 이미지 인식 모델로 글자를 읽는다
import base64
import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src import ocr
from src.chunker import _ocr_chunks
from src.ocr import OcrInputError, OcrUnavailable

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def _resp(text, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    r.text = "boom"
    return r


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.setenv("OCR_ENABLED", "1")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "test-key")


def test_gateway_backend_returns_one_line_per_text_line_with_engine_marker():
    with patch("src.ocr.requests.post", return_value=_resp("입찰 참가 자격\n\n제출 서류: 사업자등록증\n")) as post:
        lines = ocr.recognize(PNG, page_number=2, source_filename="scan.pdf")
    assert [ln.text for ln in lines] == ["입찰 참가 자격", "제출 서류: 사업자등록증"]
    assert all(ln.page_number == 2 and ln.source_filename == "scan.pdf" for ln in lines)
    assert all(ln.engine and ln.engine.startswith("gateway:") for ln in lines)
    sent = post.call_args.kwargs["json"]
    url = sent["messages"][-1]["content"][-1]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer test-key"


def test_markdown_fences_around_the_answer_are_removed():
    with patch("src.ocr.requests.post", return_value=_resp("```\n첫 줄\n둘째 줄\n```")):
        assert [ln.text for ln in ocr.recognize(PNG)] == ["첫 줄", "둘째 줄"]


def test_a_file_path_is_read_and_sent_as_its_real_type(tmp_path: Path):
    p = tmp_path / "a.jpg"
    p.write_bytes(b"\xff\xd8\xff" + b"1" * 20)
    with patch("src.ocr.requests.post", return_value=_resp("글자")) as post:
        ocr.recognize(p)
    assert post.call_args.kwargs["json"]["messages"][-1]["content"][-1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_unsupported_image_bytes_are_an_input_error_not_a_request():
    with patch("src.ocr.requests.post") as post, pytest.raises(OcrInputError):
        ocr.recognize(b"BM" + b"0" * 30)  # BMP 는 보내지 않는다
    assert post.call_count == 0


def test_service_failure_is_reported_as_unavailable_without_leaking_the_key():
    with patch("src.ocr.requests.post", return_value=_resp("", status=429)), pytest.raises(OcrUnavailable) as e:
        ocr.recognize(PNG)
    assert "429" in str(e.value) and "test-key" not in str(e.value)


def test_missing_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("AI_GATEWAY_API_KEY")
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    with pytest.raises(OcrUnavailable):
        ocr.recognize(PNG)


def test_explicitly_disabled_ocr_stays_disabled_even_with_the_gateway_backend(monkeypatch):
    monkeypatch.setenv("OCR_ENABLED", "0")
    with patch("src.ocr.requests.post") as post, pytest.raises(OcrUnavailable):
        ocr.recognize(PNG)
    assert post.call_count == 0


def test_chunks_from_the_gateway_engine_do_not_pretend_to_have_confidence_or_boxes():
    with patch("src.ocr.requests.post", return_value=_resp("가\n나\n다")):
        lines = ocr.recognize(PNG, source_filename="x.png")
    chunks = _ocr_chunks(lines, Path("x.png"), 1, "image-ocr", None, "ocr")
    assert len(chunks) == 1 and chunks[0].text == "가\n나\n다"
    src = chunks[0].source
    assert src.ocr_confidence is None and src.bbox is None and src.ocr_engine.startswith("gateway:")


def test_paddle_backend_is_unchanged_by_default(monkeypatch):
    monkeypatch.delenv("OCR_BACKEND")
    monkeypatch.setenv("OCR_ENABLED", "0")
    with pytest.raises(OcrUnavailable):
        ocr.recognize(PNG)


def test_bmp_is_converted_to_png_before_sending():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buf, "BMP")
    with patch("src.ocr.requests.post", return_value=_resp("글자")) as post:
        ocr.recognize(buf.getvalue())
    url = post.call_args.kwargs["json"]["messages"][-1]["content"][-1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")


# ---- 박스(좌표)를 받는 경우: We:Review 의 줄 묶기·겹침 제거를 그대로 쓴다 ----

def _png(w=1000, h=2000):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "PNG")
    return buf.getvalue()


def _boxed(items):
    import json
    return json.dumps([{"text": t, "box_2d": b} for t, b in items], ensure_ascii=False)


def test_boxed_answer_gives_real_pixel_boxes_scaled_to_the_image():
    # box_2d = [ymin, xmin, ymax, xmax], 0~1000 정규화 -> 이미지 1000x2000 픽셀
    with patch("src.ocr.requests.post", return_value=_resp(_boxed([("제목", [100, 100, 150, 500])]))):
        lines = ocr.recognize(_png(1000, 2000))
    assert len(lines) == 1 and lines[0].has_box
    assert lines[0].bbox == [100.0, 200.0, 500.0, 300.0]  # x0, y0, x1, y1


def test_cells_on_one_visual_row_are_joined_with_a_separator_by_the_row_grouping():
    items = [("품목", [100, 50, 120, 300]), ("수량", [102, 600, 121, 800]), ("다음 줄", [200, 50, 220, 400])]
    with patch("src.ocr.requests.post", return_value=_resp(_boxed(items))):
        lines = ocr.recognize(_png())
    rows = ocr.lines_to_rows(lines)
    assert [t for t, _ in rows] == ["품목 | 수량", "다음 줄"]


def test_boxed_chunk_keeps_real_bbox_but_no_fake_confidence():
    items = [("가", [100, 100, 120, 400]), ("나", [200, 100, 220, 400])]
    with patch("src.ocr.requests.post", return_value=_resp(_boxed(items))):
        lines = ocr.recognize(_png(1000, 1000), source_filename="x.png")
    chunk = _ocr_chunks(lines, Path("x.png"), 1, "image-ocr", None, "ocr")[0]
    assert chunk.text == "가\n나" and chunk.source.bbox == [100.0, 100.0, 400.0, 220.0]
    assert chunk.source.ocr_confidence is None and chunk.source.ocr_engine.startswith("gateway:")


def test_malformed_json_falls_back_to_plain_text_lines_without_boxes():
    with patch("src.ocr.requests.post", return_value=_resp('[{"text": "잘린 응답", "box_2d": [1, 2')):
        lines = ocr.recognize(_png())
    assert lines and all(not ln.has_box for ln in lines)


def test_alternative_text_field_names_from_the_model_are_accepted():
    import json
    raw = json.dumps([{"box_2d": [100, 100, 150, 500], "text_content": "노트북 전체"},
                      {"box_2d": [200, 100, 250, 500], "content": "삼성 모니터"},
                      {"box_2d": [300, 100, 350, 500], "label": "합계"}], ensure_ascii=False)
    with patch("src.ocr.requests.post", return_value=_resp(raw)):
        lines = ocr.recognize(_png())
    assert [ln.text for ln in lines] == ["노트북 전체", "삼성 모니터", "합계"] and all(ln.has_box for ln in lines)


def test_salvage_also_reads_alternative_field_names_from_a_cut_off_answer():
    with patch("src.ocr.requests.post", return_value=_resp('[{"box_2d": [1, 2, 3, 4], "text_content": "잘린 줄')):
        assert ocr.recognize(_png()) == []  # 닫히지 않은 문자열은 건지지 않는다(지어내지 않는다)
    with patch("src.ocr.requests.post", return_value=_resp('[{"box_2d": [1,2,3,4], "text_content": "온전한 줄"}, {"box_2d": [1')):
        assert [ln.text for ln in ocr.recognize(_png())] == ["온전한 줄"]


# ---- 리뷰 지적 반영: 조용한 유실·잘못된 입력·일시 오류 ----

def test_near_identical_boxes_of_different_cells_are_both_kept():
    items = [("품목", [100, 50, 120, 600]), ("수량", [100, 50, 120, 610])]  # 박스는 거의 같지만 글자가 다르다
    with patch("src.ocr.requests.post", return_value=_resp(_boxed(items))):
        assert [ln.text for ln in ocr.recognize(_png())] == ["품목", "수량"]


def test_the_same_line_reported_twice_is_deduplicated():
    items = [("같은 줄", [100, 50, 120, 600]), ("같은 줄", [101, 50, 121, 601])]
    with patch("src.ocr.requests.post", return_value=_resp(_boxed(items))):
        assert [ln.text for ln in ocr.recognize(_png())] == ["같은 줄"]


def test_text_with_a_bad_box_is_never_dropped():
    items = [("정상", [100, 100, 150, 500]), ("마감 2026-12-05", [10, 20, 10, 300]), ("0", [300, 100, 350, 200])]
    with patch("src.ocr.requests.post", return_value=_resp(_boxed(items))):
        lines = ocr.recognize(_png())
    assert [ln.text for ln in lines] == ["정상", "마감 2026-12-05", "0"] and all(not ln.has_box for ln in lines)


def test_nan_infinity_bool_and_overflow_boxes_are_rejected_without_crashing():
    raw = ('[{"text": "a", "box_2d": [NaN, 0, 10, 10]}, {"text": "b", "box_2d": [0, 0, Infinity, 10]}, '
           '{"text": "c", "box_2d": [true, 0, 10, 10]}, {"text": "d", "box_2d": [0, 0, 1e999, 10]}]')
    with patch("src.ocr.requests.post", return_value=_resp(raw)):
        lines = ocr.recognize(_png())
    assert [ln.text for ln in lines] == ["a", "b", "c", "d"] and all(not ln.has_box for ln in lines)


def test_bracket_prefixed_plain_text_is_kept():
    with patch("src.ocr.requests.post", return_value=_resp("[별표 1] 입찰 참가 자격\n제출 서류")):
        assert [ln.text for ln in ocr.recognize(_png())] == ["[별표 1] 입찰 참가 자격", "제출 서류"]


def test_truncated_or_empty_answers_are_reported_not_returned_as_an_empty_page():
    cut = _resp('[{"text": "가", "box_2d": [1, 1, 5, 5]}')
    cut.json.return_value["choices"][0]["finish_reason"] = "length"
    with patch("src.ocr.requests.post", return_value=cut), pytest.raises(OcrUnavailable, match="잘렸"):
        ocr.recognize(_png())
    for content in ("", None):
        r = _resp("")
        r.json.return_value["choices"][0]["message"]["content"] = content
        with patch("src.ocr.requests.post", return_value=r), pytest.raises(OcrUnavailable, match="빈 응답"):
            ocr.recognize(_png())
    with patch("src.ocr.requests.post", return_value=_resp("[]")):  # 글자가 없는 이미지는 정상적으로 빈 결과
        assert ocr.recognize(_png()) == []


def test_content_that_is_not_a_string_is_unavailable_not_a_crash():
    r = _resp("")
    r.json.return_value["choices"][0]["message"]["content"] = [{"type": "text", "text": "x"}]
    with patch("src.ocr.requests.post", return_value=r), pytest.raises(OcrUnavailable):
        ocr.recognize(_png())


def test_transient_errors_are_retried_then_succeed(monkeypatch):
    monkeypatch.setattr("src.ocr.time.sleep", lambda s: None)
    seq = [_resp("", status=429), _resp("", status=503), _resp("글자")]
    with patch("src.ocr.requests.post", side_effect=seq) as post:
        assert [ln.text for ln in ocr.recognize(_png())] == ["글자"]
    assert post.call_count == 3


def test_persistent_transient_error_gives_a_specific_message(monkeypatch):
    monkeypatch.setattr("src.ocr.time.sleep", lambda s: None)
    with patch("src.ocr.requests.post", return_value=_resp("", status=429)) as post, pytest.raises(OcrUnavailable, match="일시적") as e:
        ocr.recognize(_png())
    assert post.call_count == 3 and "429" in str(e.value)
    with patch("src.ocr.requests.post", return_value=_resp("", status=400)) as post, pytest.raises(OcrUnavailable):
        ocr.recognize(_png())
    assert post.call_count == 1  # 400 은 다시 보내도 같다


def test_webp_needs_the_webp_marker_and_wav_is_not_sent_as_an_image():
    wav = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"0" * 20
    with patch("src.ocr.requests.post") as post, pytest.raises(OcrInputError):
        ocr.recognize(wav)
    assert post.call_count == 0
    webp = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"0" * 20
    with patch("src.ocr.requests.post", return_value=_resp("글자")) as post:
        ocr.recognize(webp)
    assert post.call_args.kwargs["json"]["messages"][-1]["content"][-1]["image_url"]["url"].startswith("data:image/webp;base64,")


def test_a_very_large_image_is_shrunk_before_sending():
    from PIL import Image
    import os as _os
    buf = io.BytesIO()
    Image.frombytes("RGB", (2600, 2600), _os.urandom(2600 * 2600 * 3)).save(buf, "PNG")  # 압축이 안 되는 큰 PNG
    assert len(buf.getvalue()) > ocr.MAX_IMAGE_BYTES
    with patch("src.ocr.requests.post", return_value=_resp("글자")) as post:
        ocr.recognize(buf.getvalue())
    url = post.call_args.kwargs["json"]["messages"][-1]["content"][-1]["image_url"]["url"]
    sent = base64.b64decode(url.split(",", 1)[1])
    assert len(sent) <= ocr.MAX_IMAGE_BYTES and url.startswith("data:image/jpeg;base64,")


def test_an_image_with_too_many_pixels_is_refused_before_decoding():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("L", (9000, 9000)).save(buf, "BMP")  # 8100만 픽셀
    with patch("src.ocr.requests.post") as post, pytest.raises(OcrInputError):
        ocr.recognize(buf.getvalue())
    assert post.call_count == 0


def test_when_the_image_size_is_unknown_boxes_are_not_pretended_to_be_pixels():
    raw = _boxed([("글", [100, 100, 150, 500])])
    with patch("src.ocr._image_size", return_value=None), patch("src.ocr.requests.post", return_value=_resp(raw)):
        lines = ocr.recognize(PNG)
    assert lines and all(not ln.has_box for ln in lines)


def test_default_backend_still_goes_through_paddle(monkeypatch):
    monkeypatch.delenv("OCR_BACKEND")
    monkeypatch.setenv("OCR_ENABLED", "1")
    sentinel = []
    monkeypatch.setattr("src.ocr.normalize_image", lambda img: sentinel.append("norm") or "arr")
    monkeypatch.setattr("src.ocr.get_paddle_engine", lambda: type("E", (), {"predict": lambda s, a: sentinel.append("predict") or []})())
    with patch("src.ocr.requests.post") as post:
        ocr.recognize(PNG)
    assert sentinel == ["norm", "predict"] and post.call_count == 0
