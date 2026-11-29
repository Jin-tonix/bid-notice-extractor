# 공고 페이지 수집: 메타데이터와 첨부파일 링크 추출
import re

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel

UA = {"User-Agent": "Mozilla/5.0"}
EXT = r"(?:pdf|xlsx|xls|zip|hwp|hwpx|docx|png|jpg)"


class AttachmentLink(BaseModel):
    name: str
    url: str


class NoticePage(BaseModel):
    title: str
    agency: str
    notice_no: str
    posted: str | None = None
    deadline: str | None = None
    body_text: str
    attachments: list[AttachmentLink]


def _grab(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


def parse_notice(html: str) -> NoticePage:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style"]):
        t.decompose()
    text = " ".join(soup.get_text(" ", strip=True).split())
    title = (soup.title.get_text(strip=True) if soup.title else "").split(" — ")[0]
    links: list[AttachmentLink] = []
    for a in soup.find_all("a", href=True):
        if "downloadFile" not in a["href"]:
            continue
        label = " ".join(a.get_text(" ", strip=True).split())
        m = re.match(rf"^(?:{EXT}\s+)?(.+?\.{EXT})", label, re.I)
        links.append(AttachmentLink(name=m.group(1) if m else label, url=a["href"]))
    return NoticePage(
        title=title,
        agency=_grab(r"공고 기관\s+(\S+)", text) or "",
        notice_no=_grab(r"(R\d{2}BK\d+-\d+)", text) or "",
        posted=_grab(r"게시일\s+(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)", text),
        deadline=_grab(r"입찰 마감일시\s+(\d{4}-\d{2}-\d{2}\S*\s+\d{2}:\d{2})", text),
        body_text=text,
        attachments=links,
    )


def fetch_notice(url: str, timeout: int = 30) -> NoticePage:
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return parse_notice(r.text)
