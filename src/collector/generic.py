# 기본 어댑터: 특정 사이트의 CSS selector·URL 패턴 없이 일반 HTML 에서 공고 정보와 첨부 링크를 찾는다
import re
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from src.collector.models import AttachmentLink, NoticePage

FILE_EXTS = ("pdf", "xlsx", "xls", "zip", "hwp", "hwpx", "doc", "docx", "ppt", "pptx", "png", "jpg", "jpeg", "txt", "csv")
ATTACH_HINTS = ("download", "filedown", "file_down", "downfile", "attach", "getfile", "fileseq", "filedownload")
SKIP_SCHEMES = ("mailto:", "tel:", "javascript:", "#")
LABELS = {
    "notice_no": ("입찰공고번호", "공고번호", "공고 번호", "bid no"),
    "agency": ("발주기관", "발주 기관", "수요기관", "수요 기관", "발주처", "발주 처", "공고기관", "공고 기관"),
    "posted": ("게시일", "공고일", "등록일", "게시 일시", "공고일자"),
    "title": ("공고명(한글)", "공고명", "입찰건명", "건명", "사업명", "용역명"),
    "boundary": ("공고명(영문)", "발주계획번호", "계약방법", "제한방법"),  # 값이 어디서 끝나는지 알려 주는 다른 라벨
    "deadline": ("입찰마감일시", "입찰 마감일시", "입찰마감", "마감일시", "마감일", "견적제출기한"),
}
ALL_LABELS = sorted({w for k, ws in LABELS.items() if k != "title" or True for w in ws}, key=len, reverse=True)
DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}(?:\s*\([^)]*\))?(?:\s+\d{1,2}:\d{2})?")


def _ext_of(value: str) -> str | None:
    m = re.search(r"\.([A-Za-z0-9]{2,5})(?:$|[?#&\s])", value.strip() + " ")
    return m.group(1).lower() if m and m.group(1).lower() in FILE_EXTS else None


def _label_value(text: str, labels: tuple[str, ...], ok=lambda v: True) -> str | None:
    """텍스트에서 라벨 뒤의 값을 찾는다. 설명 문장에 먼저 나온 라벨에 속지 않도록 라벨이 나온 모든 위치를 확인한다."""
    for label in labels:
        for m in re.finditer(re.escape(label) + r"\s*[:：]?\s*", text):
            rest = text[m.end():m.end() + 120]
            cut = len(rest)
            for other in ALL_LABELS:
                k = rest.find(other)
                if 0 < k < cut:
                    cut = k
            val = rest[:cut].strip(" |:·-")
            if val and ok(val):
                return val
    return None


def _dom_value(soup: BeautifulSoup, labels: tuple[str, ...], ok=lambda v: True) -> str | None:
    """라벨 바로 뒤의 값을 읽는다: 같은 태그 안의 다음 요소(<span>라벨<b>값</b></span>), 표·정의 목록의 옆 칸(th->td, dt->dd),
    태그 없이 붙은 글자 덩어리까지 본다. 라벨만 들어 있는 짧은 요소만 라벨로 인정한다."""
    for label in labels:
        nodes = soup.find_all(string=re.compile(re.escape(label)))
        nodes.sort(key=lambda n: n.parent.name not in ("th", "dt"))  # 표·정의 목록의 라벨을 먼저 본다
        for node in nodes:
            if len(node.strip()) > len(label) + 6:
                continue  # 문장 속 단어는 라벨이 아니다
            el = node
            for _ in range(4):
                for sib in (el.next_siblings if el is not None else []):
                    val = sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib).strip()
                    val = " ".join(val.split())[:60]
                    if val:
                        if ok(val):
                            return val
                        break
                el = el.parent if el is not None else None
    return None


def _strip_label(val: str, labels: tuple[str, ...]) -> str:
    """값 앞에 라벨 글자가 다시 붙어 있으면(예: '발주기관 한국주택금융공사') 라벨을 뗀다."""
    for label in sorted(labels, key=len, reverse=True):
        if val.startswith(label):
            return val[len(label):].lstrip(" :：|-")
    return val


def _agency_ok(v: str) -> bool:
    return not re.match(r"\s*(담당|전화|이메일|연락)", v)  # 담당자 이름·연락처는 기관이 아니다


class GenericHtmlAdapter:
    name = "generic"

    def matches(self, url: str) -> bool:  # 항상 마지막 대안
        return True

    def parse(self, html: str, url: str) -> NoticePage:
        soup = BeautifulSoup(html, "html.parser")
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        text = " ".join(soup.get_text(" ", strip=True).split())
        dom = BeautifulSoup(html, "html.parser")
        agency = _dom_value(dom, LABELS["agency"], _agency_ok) or (_label_value(text, LABELS["agency"], _agency_ok) or "").split(" ")[0]
        agency = _strip_label(agency, LABELS["agency"])
        has_digit = lambda v: bool(re.search(r"\d", v.split(" ")[0]))  # noqa: E731 - 공고번호에는 숫자가 있다
        notice_no = (_dom_value(dom, LABELS["notice_no"], has_digit) or _label_value(text, LABELS["notice_no"], has_digit) or "").split(" ")[0]
        stated = _label_value(text, LABELS["title"], lambda v: len(v) >= 6)  # 페이지가 "공고명"으로 밝힌 이름이 있으면 그것을 쓴다
        return NoticePage(
            title=stated or self._title(soup),
            agency=agency[:40],
            notice_no=notice_no[:40],
            posted=self._date(_dom_value(dom, LABELS["posted"]) or text, LABELS["posted"]) or self._date(text, LABELS["posted"]),
            deadline=self._date(_dom_value(dom, LABELS["deadline"]) or text, LABELS["deadline"]) or self._date(text, LABELS["deadline"]),
            body_text=text,
            attachments=self.attachments(BeautifulSoup(html, "html.parser"), url),
        )

    @staticmethod
    def _title(soup: BeautifulSoup) -> str:
        heads = [" ".join(h.get_text(" ", strip=True).split()) for h in soup.find_all(["h1", "h2", "h3"])]
        heads = [h for h in heads if len(h) >= 12]
        og = soup.find("meta", attrs={"property": "og:title"})
        norm = lambda x: re.sub(r"[\W_]+", "", x)  # noqa: E731 - 구두점 차이를 무시하고 비교한다
        site_like = bool(og and og.get("content") and norm(og["content"]) in norm(soup.title.get_text() if soup.title else ""))
        if heads and (site_like or not og):  # og:title 이 사이트 이름이면 본문의 가장 구체적인 제목을 쓴다
            return max(heads, key=len)
        if og and og.get("content"):
            return og["content"].strip()
        h1 = soup.find("h1")
        if h1 and h1.get_text(strip=True):
            return h1.get_text(" ", strip=True)
        return soup.title.get_text(strip=True) if soup.title else ""

    @staticmethod
    def _date(text: str, labels: tuple[str, ...]) -> str | None:
        m = DATE.search(text) if len(text) <= 60 else None
        if m is None:
            val = _label_value(text, labels, lambda v: bool(DATE.search(v)))  # 날짜가 든 값만 인정한다
            m = DATE.search(val) if val else None
        return m.group(0).strip() if m else None

    def attachments(self, soup: BeautifulSoup, base_url: str) -> list[AttachmentLink]:
        out: list[AttachmentLink] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.lower().startswith(SKIP_SCHEMES):
                continue
            url = urljoin(base_url, href)
            parsed = urlparse(url)
            text = " ".join(a.get_text(" ", strip=True).split())
            query_values = [v for vs in parse_qs(parsed.query).values() for v in vs]
            name = (a.get("download") or "").strip()
            ext_sources = [name, unquote(parsed.path), text, *query_values]
            has_ext = any(_ext_of(s) for s in ext_sources if s)
            hinted = any(h in url.lower() for h in ATTACH_HINTS)
            if not (has_ext or hinted) or url in seen:
                continue
            if not name:
                name = next((s for s in [text, *query_values, unquote(parsed.path.rsplit("/", 1)[-1])]
                             if s and _ext_of(s)), text or unquote(parsed.path.rsplit("/", 1)[-1]) or url)
            seen.add(url)
            out.append(AttachmentLink(name=name, url=url))
        return out
