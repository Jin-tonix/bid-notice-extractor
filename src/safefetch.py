# 안전한 HTTP 가져오기: 리디렉션을 한 칸씩 직접 따라가며 주소를 검사하고, 크기·시간 상한을 건다
import re
import time
from types import SimpleNamespace
from urllib.parse import urljoin

import requests

from src.netguard import is_public_url


class BlockedURL(Exception):
    pass


class TooLarge(Exception):
    pass


class FetchTimeout(Exception):
    pass


def _decode(body: bytes, headers) -> str:
    m = re.search(r"charset=([\w-]+)", (headers.get("content-type") or ""), re.I)
    for enc in ([m.group(1)] if m else []) + ["utf-8", "cp949"]:
        try:
            return body.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", errors="replace")


def safe_get(url, *, strict, max_bytes, timeout, deadline=None, max_hops=5, headers=None):
    cur = url
    for _ in range(max_hops + 1):
        if strict and not is_public_url(cur, strict=True):
            raise BlockedURL(f"blocked url: {cur[:80]}")
        remaining = None if deadline is None else deadline - time.time()
        if remaining is not None and remaining <= 0:
            raise FetchTimeout("deadline")
        t = timeout if remaining is None else (min(timeout, remaining) if not isinstance(timeout, tuple)
                                                else (min(timeout[0], remaining), min(timeout[1], remaining)))
        r = requests.get(cur, headers=headers, timeout=t, allow_redirects=False, stream=True)
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
            cur = urljoin(cur, r.headers["location"])
            getattr(r, "close", lambda: None)()
            continue
        try:
            cl = r.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                raise TooLarge("content-length over cap")
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise TooLarge("body over cap")
                if deadline is not None and time.time() > deadline:
                    raise FetchTimeout("deadline")
        finally:
            getattr(r, "close", lambda: None)()
        body = bytes(buf)
        return SimpleNamespace(status_code=r.status_code, headers=r.headers, content=body, url=cur, text=_decode(body, r.headers))
    raise BlockedURL("redirect limit")
