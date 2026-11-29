# 첨부 파일 이름과 형식 정하기: Content-Disposition 파일명, 한글 깨짐 복구, 내용 시그니처로 확장자 추정
import re
from urllib.parse import unquote

SIGNATURES = ((b"%PDF", ".pdf"), (b"\x89PNG", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"PK\x03\x04", ".zip"))


def _fix_mojibake(s: str) -> str:
    """UTF-8 바이트를 latin-1 로 잘못 읽은 한글 파일명을 복구한다. 복구할 수 없으면 그대로 둔다."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def filename_from_headers(headers: dict) -> str | None:
    disp = headers.get("content-disposition") or headers.get("Content-Disposition") or ""
    m = re.search(r"filename\*\s*=\s*([^']*)''([^;]+)", disp, re.I)
    if m:
        name = unquote(m.group(2).strip().strip('"'), encoding=m.group(1) or "utf-8")
    else:
        m = re.search(r'filename\s*=\s*"?([^";]+)"?', disp, re.I)
        if not m:
            return None
        name = _fix_mojibake(m.group(1).strip())
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name or None


def infer_suffix(content: bytes) -> str | None:
    head = content[:8]
    return next((ext for sig, ext in SIGNATURES if head.startswith(sig)), None)
