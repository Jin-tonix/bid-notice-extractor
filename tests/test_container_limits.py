# xlsx/hwpx 는 zip 이라 압축 폭탄이 될 수 있다. 열기 전에 선언 크기를 본다.
import zipfile
from pathlib import Path

import pytest

from src import parser


def _zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in entries.items():
            z.writestr(n, d)
    return path


def test_hwpx_rejects_oversized_declared_total(tmp_path, monkeypatch):
    monkeypatch.setattr(parser, "MAX_CONTAINER_BYTES", 1000)
    p = _zip(tmp_path / "a.hwpx", {"Contents/section0.xml": b"a" * 5000})
    with pytest.raises(parser.ContainerTooLarge):
        parser.parse_hwpx(p)


def test_xlsx_rejects_too_many_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(parser, "MAX_CONTAINER_ENTRIES", 3)
    p = _zip(tmp_path / "a.xlsx", {f"f{i}.xml": b"x" for i in range(10)})
    with pytest.raises(parser.ContainerTooLarge):
        parser.parse_xlsx(p)


def test_hwpx_images_also_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(parser, "MAX_CONTAINER_BYTES", 1000)
    p = _zip(tmp_path / "a.hwpx", {"BinData/a.png": b"a" * 5000})
    with pytest.raises(parser.ContainerTooLarge):
        parser.hwpx_images(p)


def test_normal_hwpx_still_parses(tmp_path):
    xml = (b'<r xmlns:h="x"><h:p><h:t>hello</h:t></h:p></r>')
    p = _zip(tmp_path / "ok.hwpx", {"Contents/section0.xml": xml})
    assert parser.parse_hwpx(p) == ["hello"]
