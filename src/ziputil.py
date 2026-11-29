# 안전한 ZIP 해제: 중첩 깊이, 파일 수, 총 크기, 경로 탈출 제한
import zipfile
from pathlib import Path


def _decode_name(zi: zipfile.ZipInfo) -> str:
    if zi.flag_bits & 0x800:
        return zi.filename
    raw = None
    try:
        raw = zi.filename.encode("cp437")
    except UnicodeEncodeError:
        return zi.filename
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return zi.filename


def extract_zip(
    path: Path,
    dest: Path,
    max_depth: int = 3,
    max_files: int = 200,
    max_total_bytes: int = 200_000_000,
) -> list[Path]:
    budget = {"files": 0, "bytes": 0}
    out: list[Path] = []
    _extract(path, dest, 0, max_depth, max_files, max_total_bytes, budget, out)
    return out


def _extract(
    path: Path, dest: Path, depth: int, max_depth: int, max_files: int,
    max_bytes: int, budget: dict[str, int], out: list[Path],
) -> None:
    if depth > max_depth:
        raise ValueError("zip nesting too deep")
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ValueError(f"not a valid zip: {path.name}") from e
    with z:
        for zi in z.infolist():
            if zi.flag_bits & 0x1:
                raise ValueError("encrypted zip entry")
            if zi.is_dir():
                continue
            budget["files"] += 1
            budget["bytes"] += zi.file_size
            if budget["files"] > max_files:
                raise ValueError("too many files in zip")
            if budget["bytes"] > max_bytes:
                raise ValueError("zip too large when extracted")
            target = (dest / _decode_name(zi)).resolve()
            if root != target and root not in target.parents:
                raise ValueError(f"unsafe path in zip: {zi.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(zi) as src, open(target, "wb") as dst:
                written = 0
                while chunk := src.read(65536):
                    written += len(chunk)
                    if written > zi.file_size + 1024:
                        raise ValueError("zip entry larger than declared")
                    dst.write(chunk)
            out.append(target)
            if target.suffix.lower() == ".zip":
                _extract(target, target.with_suffix(""), depth + 1, max_depth,
                         max_files, max_bytes, budget, out)
