# OCR: PaddleOCR 3.x(PP-OCRv5 한국어) 어댑터 + We:Review(OCR-LLM) 좌표 후처리 중 입찰공고에 맞는 부분만 재사용
#
# 재사용(We:Review infra/ocr):
#   normalize_image      <- preprocess_for_ocr / safe_ocr   (유니코드 경로, bytes, PIL+EXIF, 채널·dtype 정규화)
#                            바꾼 점: 실패 시 빈 128x128 이미지를 돌려주지 않고 예외를 낸다(오류를 "텍스트 없음"으로 숨기지 않는다)
#   parse_predict        <- extract_full_results_from_ocr   (PaddleOCR 3.x predict() 구조 rec_texts/rec_scores/rec_boxes 용으로 재작성)
#                            영수증용 HEADER/FOOTER 영역 분류, 가격 판정은 제외
#   bbox_iou, dedupe_lines <- bbox_iou / dedupe_by_iou       (같은 페이지끼리, 높은 신뢰도 우선)
#   with_global_coords   <- compute_global_xy / ensure_global_coords  (페이지 간 좌표)
#   group_rows           <- sort_with_line_clustering        (y 중심 DBSCAN 줄 묶기 + 여러 줄 박스 분리)
#                            1차원에서 DBSCAN(eps, min_samples=1)은 간격이 eps 를 넘는 곳에서 자르는 것과 같아서
#                            scikit-learn 없이 같은 동작을 구현했다. 줄 안의 서로 먼 칸은 " | "로 구분해 합치지 않는다
# 가져오지 않음: 리뷰·쇼핑 노이즈, 가격 중복 제거, 상품명 두 줄 병합, 상품 이미지 탐지·마스킹, 세로 타일링, 페이지 연결
import io
import logging
import os
import statistics
import threading
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel

log = logging.getLogger(__name__)

# 공식 문서(PaddleOCR v3.7.0): ocr_version 마다 지원 언어가 다르다. 한국어 인식 모델은 PP-OCRv5 계열에 있으므로 명시한다.
OCR_VERSION = "PP-OCRv5"
DET_MODEL = "PP-OCRv5_mobile_det"
REC_MODEL = "korean_PP-OCRv5_mobile_rec"
MIN_CONFIDENCE = float(os.environ.get("OCR_MIN_CONFIDENCE", "0.3"))
IOU_DEDUPE = 0.85
_ENGINE: Any = None
_LOCK = threading.Lock()


class OcrInputError(ValueError):
    """이미지를 읽을 수 없을 때. 빈 결과로 바꾸지 않고 사용자에게 사유를 알린다."""


class OcrLine(BaseModel):
    """OCR 결과의 공통 구조. 텍스트, 신뢰도, 좌표는 청킹 전까지 버리지 않는다."""
    text: str
    confidence: float
    bbox: list[float]  # x_min, y_min, x_max, y_max (이미지 픽셀)
    page_number: int = 1
    source_filename: str = ""
    image_path: str | None = None  # HWPX 안 이미지 경로 등
    global_x: float | None = None
    global_y: float | None = None


# ----------------------------------------------------------------- 입력 정규화
def normalize_image(img: Any) -> np.ndarray:
    import cv2
    from PIL import Image, ImageOps

    try:
        if isinstance(img, (str, Path)):
            path = Path(img)
            if not path.exists():
                raise OcrInputError(f"image not found: {path.name}")
            arr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)  # 유니코드 경로 안전
        elif isinstance(img, (bytes, bytearray)):
            arr = cv2.imdecode(np.frombuffer(img, np.uint8), cv2.IMREAD_COLOR)
        elif isinstance(img, Image.Image):
            pil = ImageOps.exif_transpose(img)
            arr = np.array(pil.convert("RGB"))[:, :, ::-1].copy()  # RGB -> BGR
        elif isinstance(img, np.ndarray):
            arr = img
            if arr.ndim == 2:
                arr = cv2.cvtColor(arr.astype(np.uint8) if arr.dtype != np.uint8 else arr, cv2.COLOR_GRAY2BGR)
            elif arr.ndim == 3 and arr.shape[2] == 4:
                arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        else:
            raise OcrInputError(f"unsupported image type: {type(img).__name__}")
    except OcrInputError:
        raise
    except Exception as e:  # noqa: BLE001
        raise OcrInputError(f"cannot decode image: {type(e).__name__}") from e
    if arr is None or arr.size == 0 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise OcrInputError("empty image")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return arr


# ----------------------------------------------------------------- PaddleOCR 3.x 엔진과 결과 어댑터
def _cuda_available() -> bool:
    try:
        import paddle
        return bool(paddle.is_compiled_with_cuda()) and paddle.device.cuda.device_count() > 0
    except Exception:  # noqa: BLE001
        return False


def _device() -> str:
    """CPU 가 기본. GPU 는 요청했고 실제로 지원될 때만 쓴다."""
    if os.environ.get("OCR_DEVICE", "cpu").lower() == "gpu" and _cuda_available():
        return "gpu"
    return "cpu"


def get_paddle_engine() -> Any:
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            from paddleocr import PaddleOCR

            _ENGINE = PaddleOCR(
                ocr_version=OCR_VERSION,
                text_detection_model_name=DET_MODEL,
                text_recognition_model_name=REC_MODEL,
                use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
                device=_device())
        return _ENGINE


def _unwrap(res: Any) -> dict:
    j = getattr(res, "json", None)
    if isinstance(j, dict) and "res" in j:
        return j["res"]
    return res if isinstance(res, dict) else dict(res)


def parse_predict(results: Any, page_number: int = 1, source_filename: str = "", image_path: str | None = None,
                  min_confidence: float | None = None) -> list[OcrLine]:
    """PaddleOCR 3.x predict() 의 결과(rec_texts, rec_scores, rec_boxes 또는 rec_polys)를 OcrLine 으로 바꾼다."""
    thr = MIN_CONFIDENCE if min_confidence is None else min_confidence
    out: list[OcrLine] = []
    for res in results or []:
        d = _unwrap(res)
        texts, scores = d.get("rec_texts") or [], d.get("rec_scores") or []
        boxes = d.get("rec_boxes")
        polys = d.get("rec_polys") or d.get("dt_polys") or []
        for i, text in enumerate(texts):
            text = str(text).strip()
            conf = float(scores[i]) if i < len(scores) else 0.0
            if not text or conf < thr:
                continue
            if boxes is not None and len(boxes) > i:
                x0, y0, x1, y1 = (float(v) for v in boxes[i])
            elif i < len(polys):
                p = np.asarray(polys[i], dtype=float)
                x0, y0, x1, y1 = p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()
            else:
                continue
            out.append(OcrLine(text=text, confidence=conf, bbox=[x0, y0, x1, y1], page_number=page_number,
                               source_filename=source_filename, image_path=image_path))
    return out


# ----------------------------------------------------------------- 좌표 후처리 (We:Review 재사용)
def bbox_iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / union


def dedupe_lines(lines: list[OcrLine], iou_thresh: float = IOU_DEDUPE) -> list[OcrLine]:
    """겹치는 영역이 거의 같은 중복 결과를 지운다. 같은 페이지끼리만 비교하고 신뢰도가 높은 쪽을 남긴다."""
    kept: list[OcrLine] = []
    for ln in lines:
        dup = next((k for k in kept if k.page_number == ln.page_number and bbox_iou(k.bbox, ln.bbox) >= iou_thresh), None)
        if dup is None:
            kept.append(ln)
        elif ln.confidence > dup.confidence:
            kept[kept.index(dup)] = ln
    return kept


def with_global_coords(lines: list[OcrLine], page_height: float) -> list[OcrLine]:
    """페이지 번호를 반영한 문서 전체 좌표(global_y)를 채운다(여러 페이지가 y 축에서 겹치지 않도록 10% 간격)."""
    margin = page_height * 0.1
    return [ln.model_copy(update={"global_x": ln.bbox[0],
                                  "global_y": (ln.page_number - 1) * (page_height + margin) + ln.bbox[1]}) for ln in lines]


def _yc(ln: OcrLine) -> float:
    return (ln.bbox[1] + ln.bbox[3]) / 2


def _h(ln: OcrLine) -> float:
    return max(0.0, ln.bbox[3] - ln.bbox[1])


def group_rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    """y 중심이 가까운 글상자를 한 줄로 묶고(위에서 아래), 줄 안에서는 x 순으로 정렬한다. 페이지가 다르면 섞지 않는다."""
    rows: list[list[OcrLine]] = []
    for page in sorted({ln.page_number for ln in lines}):
        page_lines = [ln for ln in lines if ln.page_number == page]
        heights = [_h(ln) for ln in page_lines if _h(ln) > 0]
        median_h = statistics.median(heights) if heights else 1.0
        eps = max(1.0, median_h / 3.0)  # We:Review 와 같은 값: 여러 줄 박스가 한 줄 글과 묶이지 않도록 작게
        tall = [ln for ln in page_lines if _h(ln) > median_h * 1.5]  # 여러 줄이 한 박스로 인식된 경우는 따로 한 줄을 준다
        normal = sorted((ln for ln in page_lines if ln not in tall), key=_yc)
        clusters: list[list[OcrLine]] = []
        for ln in normal:  # 1차원 DBSCAN(min_samples=1)과 같다: 이웃과의 간격이 eps 를 넘으면 새 줄
            if clusters and _yc(ln) - _yc(clusters[-1][-1]) <= eps:
                clusters[-1].append(ln)
            else:
                clusters.append([ln])
        clusters += [[t] for t in tall]
        clusters.sort(key=lambda c: statistics.mean(_yc(x) for x in c))
        rows += [sorted(c, key=lambda x: x.bbox[0]) for c in clusters]
    return rows


def row_text(row: list[OcrLine]) -> str:
    """한 줄의 글상자를 이어 붙인다. 가로 간격이 글자 높이보다 크면 다른 칸(표의 열 등)으로 보고 ' | '로 구분한다."""
    if not row:
        return ""
    h = statistics.median([_h(ln) for ln in row if _h(ln) > 0] or [1.0])
    out = row[0].text
    for prev, cur in zip(row, row[1:]):
        out += (" | " if cur.bbox[0] - prev.bbox[2] > h * 1.0 else " ") + cur.text
    return out


# ----------------------------------------------------------------- 엔진 실행
def recognize(img: Any, page_number: int = 1, source_filename: str = "", image_path: str | None = None,
              engine: str | None = None) -> list[OcrLine]:
    """이미지 하나를 OCR 한다. 기본은 PaddleOCR(OCR_ENGINE=vision 이면 비교용 Apple Vision). 결과는 중복 제거 후 반환한다."""
    arr = normalize_image(img)
    which = (engine or os.environ.get("OCR_ENGINE", "paddle")).lower()
    if which == "vision":
        lines = _recognize_vision(arr, page_number, source_filename, image_path)
    else:
        results = get_paddle_engine().predict(arr)
        lines = parse_predict(results, page_number, source_filename, image_path)
    return dedupe_lines(lines)


def _recognize_vision(arr: np.ndarray, page_number: int, source_filename: str, image_path: str | None) -> list[OcrLine]:
    """macOS 전용 비교용 엔진(Apple Vision, ocrmac 선택 의존성). 서버 배포용이 아니다."""
    from ocrmac import ocrmac
    from PIL import Image

    h, w = arr.shape[:2]
    res = ocrmac.OCR(Image.fromarray(arr[:, :, ::-1]), language_preference=["ko-KR", "en-US"]).recognize()
    out = []
    for text, conf, (x, y, bw, bh) in res:  # Vision 좌표: 0~1, 원점은 왼쪽 아래
        if text.strip():
            out.append(OcrLine(text=text.strip(), confidence=float(conf),
                               bbox=[x * w, (1 - y - bh) * h, (x + bw) * w, (1 - y) * h], page_number=page_number,
                               source_filename=source_filename, image_path=image_path))
    return out


def lines_to_rows(lines: list[OcrLine]) -> list[tuple[str, list[OcrLine]]]:
    """줄 묶기 결과를 (줄 텍스트, 그 줄의 OcrLine 들)로 돌려준다. 좌표와 신뢰도는 OcrLine 에 그대로 남아 있다."""
    return [(row_text(r), r) for r in group_rows(lines) if row_text(r).strip()]
