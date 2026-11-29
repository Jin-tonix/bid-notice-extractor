# 문서 파싱: PDF는 페이지별 텍스트, XLSX는 시트별 행(실제 행 번호 유지)
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

import olefile
import openpyxl
import pymupdf
from pydantic import BaseModel


MAX_CONTAINER_BYTES = 200_000_000  # zip 안 선언 크기 합계 상한(압축 폭탄 방어)
MAX_CONTAINER_ENTRIES = 5_000


class ContainerTooLarge(ValueError):
    pass


def _check_container(path: Path) -> None:
    """xlsx/hwpx 는 zip 이다. 열기 전에 선언 크기·항목 수를 본다.
    zipfile 은 선언 크기를 넘겨 읽지 않으므로 선언값 검사로 충분하다."""
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
    if len(infos) > MAX_CONTAINER_ENTRIES:
        raise ContainerTooLarge(f"zip 항목이 너무 많습니다({len(infos)})")
    if sum(i.file_size for i in infos) > MAX_CONTAINER_BYTES:
        raise ContainerTooLarge("압축을 풀면 크기가 상한을 넘습니다")


class Sheet(BaseModel):
    name: str
    rows: list[tuple[int, list[str]]]


def parse_pdf(path: Path) -> list[tuple[int, str]]:
    with pymupdf.open(path) as doc:
        return [(i + 1, page.get_text()) for i, page in enumerate(doc)]


def parse_xlsx(path: Path) -> list[Sheet]:
    _check_container(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    sheets: list[Sheet] = []
    for ws in wb.worksheets:
        rows: list[tuple[int, list[str]]] = []
        for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = ["" if v is None else str(v).strip() for v in row]
            if any(cells):
                rows.append((idx, cells))
        if rows:
            sheets.append(Sheet(name=ws.title, rows=rows))
    return sheets


def _hwp_para_text(raw: bytes) -> str:
    # HWP PARA_TEXT: 제어문자(1~31, 줄바꿈 제외)는 8 wchar(16바이트)를 차지한다
    chars: list[str] = []
    i = 0
    while i + 1 < len(raw):
        code = int.from_bytes(raw[i:i + 2], "little")
        if code in (10, 13):
            chars.append("\n")
            i += 2
        elif code < 32 and not 24 <= code <= 31 and code != 0:
            i += 16
        elif 24 <= code <= 31 or code == 0:
            i += 2
        else:
            chars.append(chr(code))
            i += 2
    return "".join(chars).strip()


def _section_key(name: str) -> int:
    m = re.search(r"(\d+)$", name)
    return int(m.group(1)) if m else 0


def parse_hwp(path: Path) -> list[str]:
    """HWP 5.x 본문 문단 목록. 암호화 문서는 ValueError."""
    ole = olefile.OleFileIO(str(path))
    try:
        flags = int.from_bytes(ole.openstream("FileHeader").read()[36:40], "little")
        if flags & 2:
            raise ValueError("encrypted HWP")
        paras: list[str] = []
        sections = sorted((s for s in ole.listdir() if s[0] == "BodyText"), key=lambda s: _section_key(s[-1]))
        for name in sections:
            data = ole.openstream(name).read()
            if flags & 1:
                data = zlib.decompress(data, -15)
            i = 0
            while i + 4 <= len(data):
                header = int.from_bytes(data[i:i + 4], "little")
                tag, size = header & 0x3FF, (header >> 20) & 0xFFF
                i += 4
                if size == 0xFFF:
                    size = int.from_bytes(data[i:i + 4], "little")
                    i += 4
                if tag == 67:
                    text = _hwp_para_text(data[i:i + size])
                    if text:
                        paras.append(text)
                i += size
        return paras
    finally:
        ole.close()


def parse_hwpx(path: Path) -> list[str]:
    _check_container(path)
    paras: list[str] = []
    with zipfile.ZipFile(path) as z:
        names = sorted(n for n in z.namelist() if re.search(r"Contents/section\d+\.xml$", n))
        for n in names:
            root = ET.fromstring(z.read(n))
            for p in root.iter():
                if p.tag.endswith("}p"):
                    t = "".join(x.text or "" for x in p.iter() if x.tag.endswith("}t")).strip()
                    if t:
                        paras.append(t)
    return paras


def hwpx_images(path: Path) -> list[tuple[str, bytes]]:
    """HWPX 안에 삽입된 그림(BinData). 텍스트 없이 그림만 있는 문서가 있다."""
    _check_container(path)
    out: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.startswith("BinData/") and n.lower().endswith((".png", ".jpg", ".jpeg", ".bmp")):
                out.append((n, z.read(n)))
    return out
