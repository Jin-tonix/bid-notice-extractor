# 사이트 독립 수집: 일반 HTTP 먼저, JS 렌더링이 꼭 필요할 때만 Playwright. 접근 제한은 우회하지 않고 알린다.
import os
import re
from typing import Callable
from urllib.parse import unquote, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from src.collector.bluejodal import BlueJodalAdapter
from src.collector.filenames import filename_from_headers
from src.collector.generic import FILE_EXTS, GenericHtmlAdapter
from src.safefetch import BlockedURL, FetchTimeout, TooLarge, safe_get
from src.collector.models import AttachmentLink, CollectResult, Issue, NoticePage

UA = {"User-Agent": "Mozilla/5.0"}
ADAPTERS = [BlueJodalAdapter(), GenericHtmlAdapter()]  # 사이트별 어댑터를 앞에 추가하면 된다. 마지막은 항상 Generic
CAPTCHA_MARKERS = ("g-recaptcha", "h-captcha", "hcaptcha", "cf-challenge", "captcha")
MIN_TEXT = 300  # 이보다 짧고 첨부도 없으면 JS 렌더링이 필요한 빈 껍데기로 본다
FILE_CTYPES = ("application/pdf", "application/zip", "application/octet-stream", "application/vnd.", "application/haansoft",
               "application/x-hwp", "image/png", "image/jpeg")


TRACKING = re.compile(r"^(utm_.+|fbclid|gclid|mc_eid|ref_src)$", re.I)


def clean_url(url: str) -> str:
    """추적용 파라미터(utm_*, fbclid 등)는 수집에 필요 없으므로 요청 전에 지운다. 나머지는 원래 인코딩 그대로 둔다."""
    p = urlparse(url)
    keep = [pair for pair in p.query.split("&") if pair and not TRACKING.match(pair.split("=", 1)[0])]
    return urlunparse(p._replace(query="&".join(keep)))


def pick_adapter(url: str):
    return next(a for a in ADAPTERS if a.matches(url))


def render_with_playwright(url: str, timeout_ms: int = 30000) -> str:
    """JS 로 그려지는 페이지만 렌더링한다. Playwright 는 선택 의존성(requirements-optional.txt)이다."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError("playwright not installed (pip install playwright)") from e
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # 번들 브라우저가 없으면 설치된 Chrome 을 쓴다
            browser = p.chromium.launch(channel=os.environ.get("PLAYWRIGHT_CHANNEL", "chrome"))
        try:
            page = browser.new_page()
            page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            return page.content()
        finally:
            browser.close()


def _visible_text(soup: BeautifulSoup) -> str:
    s = BeautifulSoup(str(soup), "html.parser")
    for t in s(["script", "style", "noscript"]):
        t.decompose()
    return " ".join(s.get_text(" ", strip=True).split())


def _blocked_reason(html: str, soup: BeautifulSoup, text: str) -> str | None:
    """로그인 또는 접근 제한(CAPTCHA) 화면이면 유형을 돌려준다. 내용이 충분한 공고 페이지는 제외한다."""
    if len(text) > 1500:
        return None
    if soup.find("input", attrs={"type": "password"}):
        return "login_required"
    low = html.lower()
    if any(m in low for m in CAPTCHA_MARKERS):
        return "access_blocked"
    return None


def _needs_render(soup: BeautifulSoup, text: str, page: NoticePage) -> bool:
    """내용이 거의 없거나, 스크립트가 많은데 공고 정보(번호·마감일)를 하나도 못 찾은 페이지는 JS 로 그려지는 것으로 본다."""
    if len(text) < MIN_TEXT:
        return True
    return len(soup.find_all("script")) >= 3 and not (page.notice_no or page.deadline)


def _strict() -> bool:
    return os.environ.get("BIDLENS_STRICT_NET") == "1"


MAX_PAGE_BYTES = 5_000_000


def collect_notice(url: str, render: Callable[[str], str] = render_with_playwright, timeout: int = 30,
                   strict: bool | None = None, deadline: float | None = None) -> CollectResult:
    strict = _strict() if strict is None else strict
    res = CollectResult()
    url = clean_url(url) if url else url
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        res.issues.append(Issue(stage="fetch", kind="invalid_url", subject=str(url), message="http(s) URL 이 아닙니다"))
        return res
    try:
        r = safe_get(url, strict=strict, max_bytes=MAX_PAGE_BYTES, timeout=timeout, deadline=deadline, headers=UA)
    except BlockedURL:
        res.issues.append(Issue(stage="fetch", kind="access_blocked", subject=url, message="내부 주소로 연결되어 중단했습니다"))
        return res
    except (TooLarge, FetchTimeout) as e:
        res.issues.append(Issue(stage="fetch", kind="server_error", subject=url, message=type(e).__name__))
        return res
    except requests.RequestException as e:
        res.issues.append(Issue(stage="fetch", kind="network_error", subject=url, message=type(e).__name__))
        return res
    status = r.status_code
    kinds = {401: "login_required", 403: "access_blocked", 429: "access_blocked", 404: "not_found", 410: "not_found"}
    if status in kinds or status >= 500:
        res.issues.append(Issue(stage="fetch", kind=kinds.get(status, "server_error"), subject=url, message=f"HTTP {status}"))
        return res
    ctype = (r.headers.get("content-type") or "").lower()
    if not ("html" in ctype or ctype.startswith("text/") or not ctype):
        final = urlparse(r.url or url)
        name = filename_from_headers(r.headers) or unquote(final.path.rsplit("/", 1)[-1]) or "file"
        if ctype.startswith(FILE_CTYPES) or name.rsplit(".", 1)[-1].lower() in FILE_EXTS:
            res.adapter = "direct-file"
            res.page = NoticePage(title=name, attachments=[AttachmentLink(name=name, url=r.url or url)])
        else:
            res.issues.append(Issue(stage="fetch", kind="unsupported_content", subject=url, message=ctype))
        return res

    adapter = pick_adapter(url)
    res.adapter = adapter.name
    html = r.text
    soup = BeautifulSoup(html, "html.parser")
    text = _visible_text(soup)
    page = adapter.parse(html, url)
    blocked = None if page.attachments else _blocked_reason(html, soup, text)
    if blocked:
        msg = "로그인이 필요한 페이지입니다" if blocked == "login_required" else "접근 제한(CAPTCHA 등) 페이지입니다"
        res.issues.append(Issue(stage="fetch", kind=blocked, subject=url, message=msg + ". 우회하지 않습니다"))
        return res
    if not page.attachments and _needs_render(soup, text, page):  # 일반 수집으로는 내용이 없다 -> JS 렌더링 확인
        try:
            html2 = render(url)
        except Exception as e:  # noqa: BLE001 - 렌더링 실패 사유를 그대로 보여 준다
            res.issues.append(Issue(stage="render", kind="render_failed", subject=url, message=f"JS 렌더링 실패: {e}"))
            return res
        res.used_playwright = True
        page = adapter.parse(html2, url)
        if not page.attachments and len(page.body_text) < MIN_TEXT:
            res.issues.append(Issue(stage="render", kind="render_failed", subject=url, message="렌더링 후에도 공고 내용을 찾지 못했습니다"))
            return res
    if not page.attachments:
        res.issues.append(Issue(stage="fetch", kind="no_attachments_found", subject=url, message="첨부파일 링크를 찾지 못했습니다"))
    res.page = page
    return res
