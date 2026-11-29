# 안전한 ZIP 해제 테스트
import io
import zipfile
from pathlib import Path

import pytest

from src.ziputil import extract_zip


def _zip(files: dict[str, bytes], path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return path


def test_nested_zip(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("deep.txt", "hi")
    outer = _zip({"a.txt": b"x", "in.zip": inner.getvalue()}, tmp_path / "o.zip")
    names = sorted(p.name for p in extract_zip(outer, tmp_path / "out"))
    assert "a.txt" in names and "deep.txt" in names


def test_total_size_limit(tmp_path):
    z = _zip({"big.txt": b"a" * 5000}, tmp_path / "b.zip")
    with pytest.raises(ValueError):
        extract_zip(z, tmp_path / "out", max_total_bytes=1000)


def test_file_count_limit(tmp_path):
    z = _zip({f"{i}.txt": b"x" for i in range(5)}, tmp_path / "c.zip")
    with pytest.raises(ValueError):
        extract_zip(z, tmp_path / "out", max_files=3)


def test_path_traversal_rejected(tmp_path):
    z = _zip({"../evil.txt": b"x"}, tmp_path / "e.zip")
    with pytest.raises(ValueError):
        extract_zip(z, tmp_path / "out")


def test_cp949_names_decoded(tmp_path):
    name = "견적서.pdf"
    raw = name.encode("cp949")
    p = _zip({"A" * len(raw): b"x"}, tmp_path / "k.zip")
    p.write_bytes(p.read_bytes().replace(b"A" * len(raw), raw))
    names = [q.name for q in extract_zip(p, tmp_path / "out")]
    assert names == [name]


def test_depth_limit(tmp_path):
    cur = b"x"
    for _ in range(4):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("n.zip" if cur != b"x" else "leaf.txt", cur)
        cur = buf.getvalue()
    p = tmp_path / "d.zip"
    p.write_bytes(cur)
    with pytest.raises(ValueError):
        extract_zip(p, tmp_path / "out", max_depth=2)
