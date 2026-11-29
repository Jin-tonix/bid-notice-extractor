# 첨부파일 다운로드: HTML 오류 페이지는 파일로 취급하지 않는다
from pathlib import Path

import requests
from pydantic import BaseModel

from src.fetcher import UA, AttachmentLink


class DownloadResult(BaseModel):
    name: str
    path: Path | None = None
    error: str | None = None


def _valid(name: str, data: bytes) -> bool:
    ext = Path(name).suffix.lower()
    head = data[:8]
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in (".zip", ".xlsx", ".xlsm", ".hwpx", ".docx"):
        return head.startswith(b"PK\x03\x04")
    if ext == ".hwp":
        return head.startswith(b"\xd0\xcf\x11\xe0")
    return not data.lstrip()[:1] == b"<"


def _safe_name(name: str, used: set[str]) -> str:
    base = Path(name.replace("\\", "/")).name or "file"
    out, n = base, 1
    while out in used:
        n += 1
        out = f"{Path(base).stem}_{n}{Path(base).suffix}"
    used.add(out)
    return out


def download_all(links: list[AttachmentLink], dest: Path, timeout: int = 60) -> list[DownloadResult]:
    dest.mkdir(parents=True, exist_ok=True)
    out: list[DownloadResult] = []
    used: set[str] = set()
    for link in links:
        target = dest / _safe_name(link.name, used)
        if target.exists() and target.stat().st_size > 0 and _valid(target.name, target.read_bytes()[:8]):
            out.append(DownloadResult(name=link.name, path=target))
            continue
        try:
            r = requests.get(link.url, headers=UA, timeout=timeout)
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200:
                out.append(DownloadResult(name=link.name, error=f"HTTP {r.status_code}"))
            elif "text/html" in ctype:
                out.append(DownloadResult(name=link.name, error="HTML response instead of file"))
            elif not _valid(target.name, r.content):
                out.append(DownloadResult(name=link.name, error="content does not match file type"))
            else:
                target.write_bytes(r.content)
                out.append(DownloadResult(name=link.name, path=target))
        except requests.RequestException as e:
            out.append(DownloadResult(name=link.name, error=type(e).__name__))
    return out
