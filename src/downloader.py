# 첨부파일 다운로드: HTML 오류 페이지는 파일로 취급하지 않는다
import os
from pathlib import Path

import requests
from pydantic import BaseModel

from bs4 import BeautifulSoup

from src.collector.collect import UA
from src.collector.filenames import filename_from_headers, infer_suffix
from src.collector.models import AttachmentLink
from src.netguard import is_public_url
from src.safefetch import BlockedURL, FetchTimeout, TooLarge, safe_get
from src.collector.generic import FILE_EXTS


class DownloadResult(BaseModel):
    name: str
    path: Path | None = None
    error: str | None = None
    kind: str | None = None  # download_failed, login_required, access_blocked, not_found, invalid_content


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


def _has_known_ext(name: str) -> bool:
    return Path(name).suffix.lower().lstrip(".") in FILE_EXTS


def _final_target(dest: Path, target: Path, headers: dict, content: bytes, used: set[str]) -> Path | None:
    """링크 이름에 파일 확장자가 없으면(예: download.do) 서버가 준 파일명, 없으면 내용으로 확장자를 정한다."""
    if _has_known_ext(target.name):
        return target
    header_name = filename_from_headers(headers)
    if header_name and _has_known_ext(header_name):
        return dest / _safe_name(header_name, used)
    suffix = infer_suffix(content)
    return dest / _safe_name(target.name + suffix, used) if suffix else None


MAX_FILE_BYTES = 60_000_000
MAX_TOTAL_BYTES = 150_000_000
MAX_FILES = 20


def download_all(links: list[AttachmentLink], dest: Path, timeout: int = 60, strict: bool | None = None,
                 deadline: float | None = None) -> list[DownloadResult]:
    strict = os.environ.get("BIDLENS_STRICT_NET") == "1" if strict is None else strict
    total = 0
    dest.mkdir(parents=True, exist_ok=True)
    out: list[DownloadResult] = []
    used: set[str] = set()
    for i, link in enumerate(links):
        if strict and i >= MAX_FILES:
            out.append(DownloadResult(name=link.name, error="첨부 개수 상한 초과", kind="download_failed"))
            continue
        if strict and not is_public_url(link.url, strict=True):
            out.append(DownloadResult(name=link.name, error="내부 주소는 내려받지 않습니다", kind="access_blocked"))
            continue
        target = dest / _safe_name(link.name, used)
        if target.exists() and target.stat().st_size > 0 and _valid(target.name, target.read_bytes()[:8]):
            out.append(DownloadResult(name=link.name, path=target))
            continue
        try:
            r = safe_get(link.url, strict=strict, max_bytes=MAX_FILE_BYTES, timeout=timeout, deadline=deadline, headers=UA)
            total += len(r.content)
            if strict and total > MAX_TOTAL_BYTES:
                out.append(DownloadResult(name=link.name, error="첨부 합계 크기 상한 초과", kind="download_failed"))
                continue
            ctype = r.headers.get("content-type", "")
            kinds = {401: "login_required", 403: "access_blocked", 429: "access_blocked", 404: "not_found"}
            if r.status_code != 200:
                out.append(DownloadResult(name=link.name, error=f"HTTP {r.status_code}",
                                          kind=kinds.get(r.status_code, "download_failed")))
            elif "text/html" in ctype:
                login = BeautifulSoup(r.content[:20000], "html.parser").find("input", attrs={"type": "password"})
                out.append(DownloadResult(name=link.name, error="HTML response instead of file",
                                          kind="login_required" if login else "download_failed"))
            elif _has_known_ext(target.name) and not _valid(target.name, r.content):
                out.append(DownloadResult(name=link.name, error="content does not match file type", kind="invalid_content"))
            else:
                target = _final_target(dest, target, r.headers, r.content, used)
                if target is None:
                    out.append(DownloadResult(name=link.name, error="파일 형식을 알 수 없습니다(이름과 내용 모두 확인 불가)",
                                              kind="invalid_content"))
                else:
                    target.write_bytes(r.content)
                    out.append(DownloadResult(name=link.name, path=target))
        except BlockedURL:
            out.append(DownloadResult(name=link.name, error="내부 주소는 내려받지 않습니다", kind="access_blocked"))
        except (TooLarge, FetchTimeout) as e:
            out.append(DownloadResult(name=link.name, error=type(e).__name__, kind="download_failed"))
        except requests.RequestException as e:
            out.append(DownloadResult(name=link.name, error=type(e).__name__, kind="download_failed"))
    return out
