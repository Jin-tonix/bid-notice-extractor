# BlueJodal 전용 어댑터: 이 사이트에서만 필요한 정리(제목 꼬리말, 나라장터 첨부 링크 이름)만 맡는다
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from src.collector.generic import GenericHtmlAdapter
from src.collector.models import AttachmentLink, NoticePage

EXT = r"(?:pdf|xlsx|xls|zip|hwp|hwpx|docx|png|jpg)"


class BlueJodalAdapter(GenericHtmlAdapter):
    name = "bluejodal"

    def matches(self, url: str) -> bool:
        return (urlparse(url).hostname or "").lower() in ("bluejodal.kr", "www.bluejodal.kr")

    def parse(self, html: str, url: str) -> NoticePage:
        page = super().parse(html, url)
        soup = BeautifulSoup(html, "html.parser")
        page.title = page.title.split(" — ")[0].strip()
        m = re.search(r"(R\d{2}[A-Z]{2}\d+-\d+)", page.body_text)
        if m:
            page.notice_no = m.group(1)
        links: list[AttachmentLink] = []
        for a in soup.find_all("a", href=True):
            if "downloadFile" not in a["href"]:
                continue
            label = " ".join(a.get_text(" ", strip=True).split())
            nm = re.match(rf"^(?:{EXT}\s+)?(.+?\.{EXT})", label, re.I)
            links.append(AttachmentLink(name=nm.group(1) if nm else label, url=a["href"]))
        if links:
            page.attachments = links
        return page
