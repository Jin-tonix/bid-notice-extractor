# 청킹: PDF는 항목·문단 단위, XLSX는 행 단위(헤더 반복)로 묶고 출처를 보존한다
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
import os
import time
import re
from pathlib import Path
from typing import Any

import pymupdf
from openpyxl.utils import get_column_letter

from src.collector.models import Issue
from src.ocr import OcrBudget, OcrLine, OcrUnavailable, lines_to_rows, recognize
from src.parser import Sheet, hwpx_images, parse_hwp, parse_hwpx, parse_xlsx
from src.schemas import Chunk, Source

log = logging.getLogger(__name__)
MAX_OCR_PAGES = int(os.environ.get("MAX_OCR_PAGES", "10"))  # 스캔 PDF 한 파일에서 OCR 할 최대 페이지 수
MAX_CHARS = 1000  # 청크 상한. 더 작은 청크는 의미 단위(항목·문단·행)를 지키려고 허용한다
HEADING = re.compile(r"^\s*\d+\.\s+\S")
ITEM = re.compile(r"^\s*(\d+\.|[가-힣]\.|\d+\)|※|⁕|-)\s*")


def _split_long(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.다])\s+", text):
        if len(cur) + len(sent) > MAX_CHARS and cur:
            parts.append(cur)
            cur = ""
        cur += sent + " "
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _pack(units: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """항목 단위 문단을 MIN~MAX 글자 덩어리로 묶는다."""
    merged: list[tuple[str | None, str]] = []
    buf, buf_sec = "", None
    for sec, u in units:
        for piece in _split_long(u):
            if buf and len(buf) + len(piece) > MAX_CHARS:
                merged.append((buf_sec, buf))
                buf = ""
            if not buf:
                buf_sec = sec
            buf = (buf + "\n" + piece).strip()
            if len(buf) > MAX_CHARS * 0.8:
                merged.append((buf_sec, buf))
                buf = ""
    if buf:
        merged.append((buf_sec, buf))
    return merged


def _units(lines: list[str], section: str | None) -> tuple[list[tuple[str | None, str]], str | None]:
    units: list[tuple[str | None, str]] = []
    for line in lines:
        if not line.strip() or re.fullmatch(r"\s*-\s*\d+\s*-\s*", line):
            continue
        if HEADING.match(line):
            section = line.strip()
        if ITEM.match(line) or not units:
            units.append((section, line.strip()))
        else:
            units[-1] = (units[-1][0], units[-1][1] + " " + line.strip())
    return units, section


def is_scanned_page(page: "pymupdf.Page", text: str) -> bool:
    """텍스트 레이어가 거의 없고(20자 미만) 페이지의 상당 부분을 이미지가 덮고 있을 때만 스캔 페이지로 본다.
    빈 페이지나 작은 로고만 있는 페이지는 OCR 하지 않는다."""
    if len(text.strip()) >= 20:
        return False
    rect = page.rect
    area = max(1.0, rect.get_area())
    covered = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & rect
        covered += max(0.0, r.get_area())
    return covered / area >= 0.3


def _ocr_chunks(lines: list[OcrLine], path: Path, doc_idx: int, kind: str, archive: str | None, id_prefix: str,
                page: int | None = None, image_path: str | None = None) -> list[Chunk]:
    """OCR 줄을 읽기 순서(줄 묶기, 먼 칸은 ' | ')로 이어 chunk 로 만든다. 신뢰도·좌표·출처는 chunk 에 그대로 남긴다."""
    chunks: list[Chunk] = []
    buf: list[tuple[str, list[OcrLine]]] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        if not buf:
            return
        used = [ln for _, row in buf for ln in row]
        if used[0].engine and not used[0].has_box:  # 이미지 인식 모델이 글자만 준 경우: 좌표·신뢰도 가짜 값을 채우지 않는다
            chunks.append(Chunk(
                chunk_id=f"doc_{doc_idx:02d}_{id_prefix}_{len(chunks) + 1:03d}",
                text="\n".join(t for t, _ in buf),
                source=Source(filename=path.name, file_type=kind, page=page, archive=archive, image_path=image_path,
                              ocr_engine=used[0].engine)))
            buf, size = [], 0
            return
        xs0, ys0 = min(ln.bbox[0] for ln in used), min(ln.bbox[1] for ln in used)
        xs1, ys1 = max(ln.bbox[2] for ln in used), max(ln.bbox[3] for ln in used)
        chunks.append(Chunk(
            chunk_id=f"doc_{doc_idx:02d}_{id_prefix}_{len(chunks) + 1:03d}",
            text="\n".join(t for t, _ in buf),
            source=Source(filename=path.name, file_type=kind, page=page, archive=archive, image_path=image_path,
                          ocr_confidence=None if used[0].engine else round(sum(ln.confidence for ln in used) / len(used), 3),
                          bbox=[xs0, ys0, xs1, ys1], ocr_engine=used[0].engine),
            ocr_lines=[ln.model_dump(exclude_none=True, exclude=None if not ln.has_box else {"has_box"}) for ln in used]))
        buf, size = [], 0

    rows = [(ln.text, [ln]) for ln in lines if ln.text.strip()] if lines and lines[0].engine and not lines[0].has_box else lines_to_rows(lines)
    for text, row in rows:
        if buf and size + len(text) > MAX_CHARS:
            flush()
        buf.append((text, row))
        size += len(text) + 1
    flush()
    return chunks


_MUPDF_LOCK = threading.Lock()  # PyMuPDF 는 여러 스레드에서 동시에 쓰면 안전하지 않다: 파일을 동시에 읽어도 PyMuPDF 작업은 한 번에 하나만 한다


def _expired(budget: OcrBudget | None) -> bool:
    return budget is not None and time.time() > budget.deadline


def _ocr_workers() -> int:
    """한 파일 안에서 동시에 OCR 할 수. 이미지 인식 모델(OCR_BACKEND=gateway)일 때만 동시에 한다(PaddleOCR 엔진은 한 번에 하나)."""
    if os.environ.get("OCR_BACKEND") != "gateway":
        return 1
    try:
        return max(1, min(int(os.environ.get("OCR_FILE_PARALLEL", "4")), 8))
    except ValueError:
        return 4


def _pdf_dpi() -> int:
    """스캔 페이지 렌더링 해상도. PaddleOCR 은 200, 이미지 인식 모델은 150(공고문 1쪽 시험: 10초에서 5초, 글자 일치율 0.996에서 0.998)."""
    try:
        return max(72, min(int(os.environ["OCR_PDF_DPI"]), 300))
    except (KeyError, ValueError):
        return 150 if os.environ.get("OCR_BACKEND") == "gateway" else 200


def _take(budget: OcrBudget | None) -> None:
    if budget is not None and not budget.take():
        raise OcrUnavailable("요청 하나가 쓸 수 있는 OCR 호출 수나 시간 상한에 닿아 건너뛰었습니다")


def _pdf_chunks(path: Path, doc_idx: int, archive: str | None, budget: OcrBudget | None = None) -> tuple[list[Chunk], int, int]:
    ocr_done = skipped = unavailable = 0
    section: str | None = None
    items: list[tuple[str, Any, Any]] = []  # 페이지 순서대로: ("chunks", [Chunk], None) 또는 ("ocr", page_no, png)
    with _MUPDF_LOCK:
        doc = pymupdf.open(path)
        n_pages = len(doc)
    try:
        for page_no in range(1, n_pages + 1):
            png: bytes | None = None
            render_failed = False
            with _MUPDF_LOCK:  # 페이지 읽기·렌더링만 잠그고, 느린 OCR 호출은 잠금 밖에서 한다
                page = doc[page_no - 1]
                text = page.get_text()
                scanned = is_scanned_page(page, text)
                if scanned and ocr_done < MAX_OCR_PAGES:
                    try:
                        png = page.get_pixmap(dpi=_pdf_dpi()).tobytes("png")
                    except Exception as e:  # 페이지 하나의 렌더링 실패가 다른 페이지를 버리지 않게 한다
                        log.error("render failed on page %s of %s: %s", page_no, path.name, e)
                        render_failed = True
            if render_failed:
                continue
            if scanned:
                if png is None:
                    skipped += 1  # 페이지 수가 많은 스캔 PDF 는 앞쪽만 OCR 하고 나머지는 건너뛴 사실을 알린다
                    continue
                ocr_done += 1
                items.append(("ocr", page_no, png))
                continue
            if not text.strip():
                log.warning("no text on page %s of %s", page_no, path.name)
                continue
            units, section = _units(text.split("\n"), section)
            items.append(("chunks", [Chunk(
                chunk_id=f"doc_{doc_idx:02d}_page_{page_no:02d}_{n:03d}", text=body,
                source=Source(filename=path.name, file_type="pdf", page=page_no, section=sec, archive=archive),
            ) for n, (sec, body) in enumerate(_pack(units), start=1)], None))
    finally:
        with _MUPDF_LOCK:
            doc.close()
    # OCR 호출 수·시간 상한은 페이지 순서대로 쓴다(동시에 읽어도 어느 페이지가 상한에 걸리는지 같다)
    jobs: list[tuple[int, int, bytes]] = []
    for idx, (kind, a, b) in enumerate(items):
        if kind != "ocr":
            continue
        try:
            _take(budget)
        except OcrUnavailable:
            unavailable += 1  # 이 환경에서는 OCR 을 쓸 수 없다: 건너뛰고 알린다
            continue
        jobs.append((idx, a, b))
    results: dict[int, list[OcrLine] | None] = {}

    def read(job: tuple[int, int, bytes]) -> tuple[int, list[OcrLine] | None, bool]:
        idx, page_no, png = job
        if _expired(budget):  # 앞에서 호출 수를 미리 잡았어도 시간 상한은 실제 호출 직전에 다시 본다
            return idx, None, True
        try:
            return idx, _ocr_pdf_page(png, page_no, path.name), False
        except OcrUnavailable:
            return idx, None, True
        except Exception as e:  # OCR 실패가 다른 페이지를 버리지 않게 한다
            log.error("OCR failed on page %s of %s: %s", page_no, path.name, e)
            return idx, None, False
    if jobs:
        with ThreadPoolExecutor(max_workers=min(_ocr_workers(), len(jobs))) as pool:
            for idx, lines, unavail in pool.map(read, jobs):
                results[idx] = lines
                unavailable += 1 if unavail else 0
    out: list[Chunk] = []
    for idx, (kind, a, b) in enumerate(items):
        if kind == "chunks":
            out += a
        elif results.get(idx) is not None:
            out += _ocr_chunks(results[idx], path, doc_idx, "pdf-ocr", archive, f"page_{a:02d}", page=a)
    return out, skipped, unavailable


def _ocr_pdf_page(png: bytes, page_no: int, filename: str) -> list[OcrLine]:
    return recognize(png, page_number=page_no, source_filename=filename)


def _lines_chunks(lines: list[str], path: Path, doc_idx: int, kind: str,
                  archive: str | None, tag: str) -> list[Chunk]:
    units, _ = _units(lines, None)
    return [
        Chunk(chunk_id=f"doc_{doc_idx:02d}_{tag}_{n:03d}", text=body,
              source=Source(filename=path.name, file_type=kind, section=sec, archive=archive))
        for n, (sec, body) in enumerate(_pack(units), start=1)
    ]


def _hwpx_chunks(path: Path, doc_idx: int, archive: str | None, budget: OcrBudget | None = None) -> tuple[list[Chunk], int]:
    """XML 본문은 본문대로, 안에 든 이미지는 이미지별로 OCR 해서 별도 chunk 로 만든다(본문에 이어 붙이지 않는다)."""
    chunks = _lines_chunks(parse_hwpx(path), path, doc_idx, "hwpx", archive, "body")
    unavailable = 0
    jobs: list[tuple[int, str, bytes]] = []
    for k, (name, data) in enumerate(hwpx_images(path), start=1):
        try:
            _take(budget)  # 호출 수·시간 상한은 그림 순서대로 쓴다
        except OcrUnavailable:
            unavailable += 1
            continue
        jobs.append((k, name, data))

    def read(job: tuple[int, str, bytes]) -> tuple[int, str, list[OcrLine] | None, bool]:
        k, name, data = job
        if _expired(budget):
            return k, name, None, True
        try:
            return k, name, recognize(data, source_filename=path.name, image_path=name), False
        except OcrUnavailable:
            return k, name, None, True
        except Exception as e:  # noqa: BLE001 - 이미지 하나의 OCR 실패가 본문과 다른 이미지를 버리지 않게 한다
            log.error("OCR failed for %s in %s: %s", name, path.name, e)
            return k, name, None, False
    if jobs:
        with ThreadPoolExecutor(max_workers=min(_ocr_workers(), len(jobs))) as pool:
            for k, name, lines, unavail in pool.map(read, jobs):
                unavailable += 1 if unavail else 0
                if lines is not None:
                    chunks += _ocr_chunks(lines, path, doc_idx, "hwpx-image-ocr", archive, f"img_{k:02d}", image_path=name)
    return chunks, unavailable


def _xlsx_chunks(path: Path, doc_idx: int, archive: str | None) -> list[Chunk]:
    out: list[Chunk] = []
    for s_idx, sheet in enumerate(parse_xlsx(path), start=1):
        header = _header(sheet)
        n = 0
        buf: list[tuple[int, list[str]]] = []
        size = 0
        for row in sheet.rows:
            line = _row_text(row[1], header)
            if buf and size + len(line) > MAX_CHARS:
                n += 1
                out.append(_xlsx_chunk(path, doc_idx, s_idx, n, sheet.name, header, buf, archive))
                buf, size = [], 0
            buf.append(row)
            size += len(line)
        if buf:
            n += 1
            out.append(_xlsx_chunk(path, doc_idx, s_idx, n, sheet.name, header, buf, archive))
    return out


def _header(sheet: Sheet) -> list[str] | None:
    for _, cells in sheet.rows:
        if sum(1 for c in cells if c) >= 3:
            return cells
    return None


def _row_text(cells: list[str], header: list[str] | None) -> str:
    if header and cells is not header:
        pairs = [f"{h}={c}" for h, c in zip(header, cells) if c]
        return " | ".join(pairs) if pairs else " | ".join(c for c in cells if c)
    return " | ".join(c for c in cells if c)


def _xlsx_chunk(path: Path, doc_idx: int, s_idx: int, n: int, name: str,
                header: list[str] | None, rows: list[tuple[int, list[str]]],
                archive: str | None) -> Chunk:
    width = max(len(c) for _, c in rows)
    r1, r2 = rows[0][0], rows[-1][0]
    head = "" if header is None else "헤더: " + " | ".join(c for c in header if c) + "\n"
    body = "\n".join(f"[행{r}] " + _row_text(c, header) for r, c in rows)
    return Chunk(
        chunk_id=f"doc_{doc_idx:02d}_sheet_{s_idx:02d}_{n:03d}",
        text=head + body,
        source=Source(filename=path.name, file_type="xlsx", sheet=name,
                      cell_range=f"A{r1}:{get_column_letter(width)}{r2}", archive=archive),
    )


SUPPORTED = {".pdf": "pdf", ".xlsx": "zip", ".xlsm": "zip", ".hwp": "ole", ".hwpx": "zip",
             ".png": "png", ".jpg": "jpg", ".jpeg": "jpg"}  # 확장자 -> 기대하는 실제 형식
MAGIC = ((b"%PDF", "pdf"), (b"PK\x03\x04", "zip"), (b"\xd0\xcf\x11\xe0", "ole"), (b"\x89PNG", "png"),
         (b"\xff\xd8\xff", "jpg"))


def sniff_kind(path: Path) -> str:
    head = path.read_bytes()[:8]
    return next((k for sig, k in MAGIC if head.startswith(sig)), "unknown")


def parse_file(path: Path, doc_index: int, archive: str | None = None,
               budget: OcrBudget | None = None) -> tuple[list[Chunk], Issue | None]:
    """파일 하나를 chunk 로 만든다. 실패하거나 지원하지 않으면 파일명과 사유가 담긴 Issue 를 함께 돌려준다."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        return [], Issue(stage="parse", kind="unsupported_format", subject=path.name,
                         message=f"지원하지 않는 형식입니다({suffix or '확장자 없음'})")
    actual = sniff_kind(path)
    if actual not in ("unknown", SUPPORTED[suffix]):
        return [], Issue(stage="parse", kind="extension_mismatch", subject=path.name,
                         message=f"확장자는 {suffix}인데 실제 형식은 {actual}입니다")
    try:
        if suffix == ".pdf":
            chunks, skipped, unavailable = _pdf_chunks(path, doc_index, archive, budget)
            if unavailable:
                return chunks, Issue(stage="parse", kind="ocr_unavailable", subject=path.name,
                                     message=f"이 환경에서는 OCR 을 쓸 수 없어 스캔 페이지 {unavailable}장을 건너뛰었습니다")
            if skipped:
                return chunks, Issue(stage="parse", kind="ocr_truncated", subject=path.name,
                                     message=f"스캔 페이지 {skipped}장은 OCR 하지 않았습니다(상한 {MAX_OCR_PAGES}장)")
        elif suffix in (".xlsx", ".xlsm"):
            chunks = _xlsx_chunks(path, doc_index, archive)
        elif suffix == ".hwp":
            chunks = _lines_chunks(parse_hwp(path), path, doc_index, "hwp", archive, "body")
        elif suffix == ".hwpx":
            chunks, unavailable = _hwpx_chunks(path, doc_index, archive, budget)
            if unavailable and not chunks:
                return chunks, Issue(stage="parse", kind="ocr_unavailable", subject=path.name,
                                     message=f"이 환경에서는 OCR 을 쓸 수 없어 이미지 {unavailable}개를 건너뛰었습니다")
        else:
            _take(budget)
            chunks = _ocr_chunks(recognize(path, source_filename=path.name), path, doc_index, "image-ocr", archive, "ocr")
    except OcrUnavailable as e:
        return [], Issue(stage="parse", kind="ocr_unavailable", subject=path.name,
                         message=f"이 환경에서는 OCR 을 쓸 수 없어 건너뛰었습니다({e})")
    except Exception as e:  # 한 파일 실패가 전체를 멈추지 않게 하되 사유는 남긴다
        log.error("failed to parse %s: %s", path.name, type(e).__name__)
        return [], Issue(stage="parse", kind="parse_failed", subject=path.name, message=f"{type(e).__name__}: {str(e)[:100]}")
    if not chunks:
        return [], Issue(stage="parse", kind="no_text", subject=path.name, message="읽을 수 있는 텍스트가 없습니다")
    return chunks, None


def build_chunks(path: Path, doc_index: int, archive: str | None = None) -> list[Chunk]:
    return parse_file(path, doc_index, archive)[0]
