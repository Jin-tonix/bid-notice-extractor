# 첨부파일 다운로드: HTML 오류 페이지는 파일로 취급하지 않는다
from pathlib import Path

import requests
from pydantic import BaseModel

from src.fetcher import UA, AttachmentLink


class DownloadResult(BaseModel):
    name: str
    path: Path | None = None
    error: str | None = None


def download_all(links: list[AttachmentLink], dest: Path, timeout: int = 60) -> list[DownloadResult]:
    dest.mkdir(parents=True, exist_ok=True)
    out: list[DownloadResult] = []
    for link in links:
        target = dest / link.name
        if target.exists() and target.stat().st_size > 0:
            out.append(DownloadResult(name=link.name, path=target))
            continue
        try:
            r = requests.get(link.url, headers=UA, timeout=timeout)
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200:
                out.append(DownloadResult(name=link.name, error=f"HTTP {r.status_code}"))
            elif "text/html" in ctype:
                out.append(DownloadResult(name=link.name, error="HTML response instead of file"))
            else:
                target.write_bytes(r.content)
                out.append(DownloadResult(name=link.name, path=target))
        except requests.RequestException as e:
            out.append(DownloadResult(name=link.name, error=type(e).__name__))
    return out
