# 첨부파일 다운로드: HTML 오류 페이지는 파일로 취급하지 않는다
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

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


def _notify(on_event: Callable[[dict], None] | None, done: int, total: int) -> None:
    if on_event is None:
        return
    try:
        on_event({"event": "progress", "stage": "download", "what": "files", "done": done, "total": total})
    except Exception:  # noqa: BLE001 - 진행 표시가 다운로드를 막지 않는다
        pass


_RETRY_STATUS = (429, 500, 502, 503, 504)


def _parallel() -> int:
    """동시에 받을 파일 수. 기본 4, 잘못된 값은 4, 범위(1~8)를 벗어나면 가장 가까운 값."""
    try:
        v = int(os.environ.get("DOWNLOAD_PARALLEL", "4"))
    except ValueError:
        return 4
    return max(1, min(v, 8))


def _notify(on_event: Callable[[dict], None] | None, done: int, total: int) -> None:
    if on_event is None:
        return
    try:
        on_event({"event": "progress", "stage": "download", "what": "files", "done": done, "total": total})
    except Exception:  # noqa: BLE001 - 진행 표시가 다운로드를 막지 않는다
        pass


def _get(link: AttachmentLink, strict: bool, timeout: int, deadline: float | None) -> Any:
    """네트워크 요청 하나. 일시적인 오류(429·5xx)는 짧게 쉬었다가 한 번만 다시 보낸다(남은 시간이 있을 때만)."""
    r = safe_get(link.url, strict=strict, max_bytes=MAX_FILE_BYTES, timeout=timeout, deadline=deadline, headers=UA)
    if r.status_code in _RETRY_STATUS:
        try:
            wait = min(max(float((r.headers or {}).get("retry-after", 1.5)), 0.5), 5.0)
        except (TypeError, ValueError):
            wait = 1.5
        if deadline is None or time.time() + wait < deadline:
            time.sleep(wait)
            r = safe_get(link.url, strict=strict, max_bytes=MAX_FILE_BYTES, timeout=timeout, deadline=deadline, headers=UA)
    return r


def download_all(links: list[AttachmentLink], dest: Path, timeout: int = 60, strict: bool | None = None,
                 deadline: float | None = None, on_event: Callable[[dict], None] | None = None) -> list[DownloadResult]:
    """첨부를 받는다. 네트워크로 받는 일(주소 검사 포함)만 미리 동시에 하고, 저장 이름 정하기·캐시 확인·검증·합계 상한은
    예전과 똑같이 링크 순서대로 한다(그래서 이름과 결과가 순서대로 받을 때와 같다)."""
    strict = os.environ.get("BIDLENS_STRICT_NET") == "1" if strict is None else strict
    total = 0
    dest.mkdir(parents=True, exist_ok=True)
    out: list[DownloadResult] = []
    used: set[str] = set()
    n = len(links)
    abort = threading.Event()  # 중간에 예외가 나면 아직 시작하지 않은 요청과 알림을 멈춘다
    lock = threading.Lock()
    done_count = [0]

    def worker(i: int) -> tuple[str, Any]:
        link = links[i]
        res: tuple[str, Any]
        if abort.is_set():
            res = ("exc", FetchTimeout("aborted"))
        elif strict and not is_public_url(link.url, strict=True):  # 예전에도 받기 전에 하던 검사다(이제 동시에 한다)
            res = ("blocked", None)
        else:
            try:
                res = ("ok", _get(link, strict, timeout, deadline))
            except Exception as e:  # noqa: BLE001 - 3단계에서 같은 예외를 다시 던져 예전과 똑같이 처리한다
                res = ("exc", e)
        with lock:  # 끝난 순서대로 센다(알림은 큐에 넣기만 하므로 오래 잡지 않는다)
            done_count[0] += 1
            if not abort.is_set():
                _notify(on_event, done_count[0], n)
        return res

    def speculative_cached(link: AttachmentLink) -> bool:
        """이미 받아 둔 파일이면 미리 받지 않는다(정확한 이름은 3단계에서 순서대로 다시 정한다)."""
        t = dest / _safe_name(link.name, set())
        return t.exists() and t.stat().st_size > 0 and _valid(t.name, t.read_bytes()[:8])

    prefetch = [i for i, link in enumerate(links) if not (strict and i >= MAX_FILES) and not speculative_cached(link)]
    done_count[0] = n - len(prefetch)  # 받을 필요가 없는 링크는 처음부터 끝난 것으로 센다
    if n:
        _notify(on_event, done_count[0], n)
    window = 2 * _parallel()  # 미리 받아 두는 응답은 소비 순서보다 이만큼만 앞서게 한다(메모리 보호)
    futures: dict[int, Any] = {}
    nxt = [0]
    pool = ThreadPoolExecutor(max_workers=min(_parallel(), max(1, len(prefetch))))

    def top_up() -> None:
        while nxt[0] < len(prefetch) and len(futures) < window and not (strict and total > MAX_TOTAL_BYTES):
            i = prefetch[nxt[0]]
            nxt[0] += 1
            futures[i] = pool.submit(worker, i)
    try:
        top_up()
        for i, link in enumerate(links):
            if strict and i >= MAX_FILES:
                out.append(DownloadResult(name=link.name, error="첨부 개수 상한 초과", kind="download_failed"))
                continue
            fut = futures.pop(i, None)
            top_up()
            res = fut.result() if fut is not None else None
            if res is None and strict and not is_public_url(link.url, strict=True):  # 미리 받지 않은 링크(캐시 추정 또는 합계 상한 이후)
                res = ("blocked", None)
            if res is not None and res[0] == "blocked":
                out.append(DownloadResult(name=link.name, error="내부 주소는 내려받지 않습니다", kind="access_blocked"))
                continue
            target = dest / _safe_name(link.name, used)
            if target.exists() and target.stat().st_size > 0 and _valid(target.name, target.read_bytes()[:8]):
                out.append(DownloadResult(name=link.name, path=target))
                continue
            if res is None and strict and total > MAX_TOTAL_BYTES:  # 합계 상한을 넘은 뒤의 링크는 받지 않고 같은 사유로 표시한다
                out.append(DownloadResult(name=link.name, error="첨부 합계 크기 상한 초과", kind="download_failed"))
                continue
            try:
                if res is None:
                    res = ("ok", _get(link, strict, timeout, deadline))  # 순서대로 받던 때와 같은 자리에서 받는다
                if res[0] == "exc":
                    raise res[1]
                r = res[1]
                res = None  # 응답 참조를 놓아 메모리를 일찍 돌려준다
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
    finally:
        abort.set()
        pool.shutdown(wait=False, cancel_futures=True)
    return out
