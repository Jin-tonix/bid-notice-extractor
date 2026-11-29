# 파싱·청킹 테스트: 실제 첨부파일(있으면)과 합성 xlsx
import glob
from pathlib import Path

import openpyxl
import pytest

from src.chunker import build_chunks
from src.parser import parse_xlsx

RAW = Path(__file__).parent.parent / "data" / "raw"
PDFS = glob.glob(str(RAW / "*공고문*.pdf"))
XLSX = glob.glob(str(RAW / "*물품내역서*.xlsx"))


def _make_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "내역"
    ws["A1"] = "제목행"
    ws.merge_cells("A1:C1")
    ws.append([])
    ws.append(["품목", "수량", "단가"])
    ws.append(["노트북", 2, 1000])
    ws.append([])
    ws.append(["모니터", 3, 500])
    wb.save(path)
    return path


def test_xlsx_keeps_real_row_numbers_and_skips_empty(tmp_path):
    sheets = parse_xlsx(_make_xlsx(tmp_path / "a.xlsx"))
    rows = dict(sheets[0].rows)
    assert 4 in rows and rows[4][0] == "노트북"
    assert 5 not in rows and 6 in rows


def test_xlsx_chunk_range_and_header_repeated(tmp_path):
    chunks = build_chunks(_make_xlsx(tmp_path / "a.xlsx"), 2)
    assert chunks and all(c.source.sheet == "내역" for c in chunks)
    assert all(c.source.cell_range and ":" in c.source.cell_range for c in chunks)
    assert all("품목" in c.text for c in chunks)
    assert "노트북" in " ".join(c.text for c in chunks)


def test_unsupported_suffix_returns_empty(tmp_path):
    f = tmp_path / "x.xyz"
    f.write_bytes(b"x")
    assert build_chunks(f, 1) == []


@pytest.mark.skipif(not PDFS, reason="raw PDF not downloaded")
def test_real_pdf_chunks():
    chunks = build_chunks(Path(PDFS[0]), 1)
    assert chunks and all(c.source.page and c.source.page >= 1 for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert max(len(c.text) for c in chunks) <= 1000
    assert any("견적제출자격" in c.text for c in chunks)


@pytest.mark.skipif(not XLSX, reason="raw xlsx not downloaded")
def test_real_xlsx_chunks():
    chunks = build_chunks(Path(XLSX[0]), 2)
    assert chunks and all(c.source.cell_range for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)


EX = list((RAW.parent / "extracted").glob("*/*"))


@pytest.mark.skipif(not EX, reason="zip not extracted")
def test_every_zip_member_is_read():
    """ZIP 안의 모든 파일(pdf/hwp/hwpx/png)이 청크를 만든다."""
    empty = [p.name for p in EX if not build_chunks(p, 9)]
    assert empty == []
