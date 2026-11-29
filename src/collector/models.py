# 수집 단계 공통 모델: 공고 페이지, 첨부 링크, 사용자에게 보여 줄 문제(Issue)
from typing import Literal

from pydantic import BaseModel, Field


class AttachmentLink(BaseModel):
    name: str
    url: str


class NoticePage(BaseModel):
    title: str = ""
    agency: str = ""
    notice_no: str = ""
    posted: str | None = None
    deadline: str | None = None
    body_text: str = ""
    attachments: list[AttachmentLink] = Field(default_factory=list)


IssueStage = Literal["fetch", "render", "download", "parse"]


class Issue(BaseModel):
    """수집·처리 중 생긴 문제. 우회하지 않고 단계, 유형, 대상, 사유를 그대로 사용자에게 알린다."""
    stage: IssueStage
    kind: str  # invalid_url, network_error, login_required, access_blocked, not_found, render_failed, ...
    subject: str = ""
    message: str = ""


class CollectResult(BaseModel):
    page: NoticePage | None = None
    issues: list[Issue] = Field(default_factory=list)
    adapter: str = ""
    used_playwright: bool = False
