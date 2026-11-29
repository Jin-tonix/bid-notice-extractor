# 청킹: PDF는 항목·문단 단위, XLSX는 행 단위(헤더 반복)로 묶고 출처를 보존한다
import logging
import re
import tempfile
from pathlib import Path

import pymupdf
from openpyxl.utils import get_column_letter

from src.parser import Sheet, hwpx_images, ocr_image, parse_hwp, parse_hwpx, parse_xlsx
from src.schemas import Chunk, Source

log = logging.getLogger(__name__)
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


def _pdf_chunks(path: Path, doc_idx: int, archive: str | None) -> list[Chunk]:
    out: list[Chunk] = []
    section: str | None = None
    with pymupdf.open(path) as doc:
        for page_no, page in enumerate(doc, start=1):
            text = page.get_text()
            kind = "pdf"
            if len(text.strip()) < 20:  # 스캔 페이지에만 OCR
                kind = "pdf-ocr"
                try:
                    text = _ocr_pdf_page(page)
                except Exception as e:  # OCR 실패가 다른 페이지를 버리지 않게 한다
                    log.error("OCR failed on page %s of %s: %s", page_no, path.name, e)
                    text = ""
            if not text.strip():
                log.warning("no text on page %s of %s", page_no, path.name)
                continue
            units, section = _units(text.split("\n"), section)
            for n, (sec, body) in enumerate(_pack(units), start=1):
                out.append(Chunk(
                    chunk_id=f"doc_{doc_idx:02d}_page_{page_no:02d}_{n:03d}",
                    text=body,
                    source=Source(filename=path.name, file_type=kind, page=page_no,
                                  section=sec, archive=archive),
                ))
    return out


def _ocr_pdf_page(page: "pymupdf.Page") -> str:
    with tempfile.TemporaryDirectory() as d:
        img = Path(d) / "p.png"
        page.get_pixmap(dpi=200).save(img)
        return "\n".join(ocr_image(img))


def _lines_chunks(lines: list[str], path: Path, doc_idx: int, kind: str,
                  archive: str | None, tag: str) -> list[Chunk]:
    units, _ = _units(lines, None)
    return [
        Chunk(chunk_id=f"doc_{doc_idx:02d}_{tag}_{n:03d}", text=body,
              source=Source(filename=path.name, file_type=kind, section=sec, archive=archive))
        for n, (sec, body) in enumerate(_pack(units), start=1)
    ]


def _hwpx_chunks(path: Path, doc_idx: int, archive: str | None) -> list[Chunk]:
    lines = parse_hwpx(path)
    for name, data in hwpx_images(path):
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / Path(name).name
            img.write_bytes(data)
            try:
                lines += ocr_image(img)
            except Exception as e:
                log.error("OCR failed for %s in %s: %s", name, path.name, e)
    return _lines_chunks(lines, path, doc_idx, "hwpx", archive, "body")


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


def build_chunks(path: Path, doc_index: int, archive: str | None = None) -> list[Chunk]:
    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            return _pdf_chunks(path, doc_index, archive)
        if suffix in (".xlsx", ".xlsm"):
            return _xlsx_chunks(path, doc_index, archive)
        if suffix == ".hwp":
            return _lines_chunks(parse_hwp(path), path, doc_index, "hwp", archive, "body")
        if suffix == ".hwpx":
            return _hwpx_chunks(path, doc_index, archive)
        if suffix in (".png", ".jpg", ".jpeg"):
            return _lines_chunks(ocr_image(path), path, doc_index, "image-ocr", archive, "ocr")
    except Exception as e:  # 한 파일 실패가 전체를 멈추지 않게 한다
        log.error("failed to parse %s: %s", path.name, type(e).__name__)
        return []
    log.warning("unsupported file type, skipped: %s", path.name)
    return []
