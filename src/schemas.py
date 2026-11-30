# 공통 데이터 모델: 청크, 추출 항목, 결과
import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["required", "conditional", "recommended", "unclear"]
Verification = Literal["verified", "failed", "unchecked"]
# 제출 시점: 입찰 때 내는 서류 / 낙찰자만(또는 요청받았을 때) 내는 서류 / 계약·납품 단계에서 내거나 발급하는 서류
Stage = Literal["bid_submission", "awardee_only", "contract_execution", "unclear"]
Submitter = Literal["bidder", "awardee", "contractor", "unclear"]
NOT_FOUND = "not_found"  # 공고에 적혀 있지 않은 값은 추론해서 채우지 않고 이렇게 표시한다


class Source(BaseModel):
    filename: str
    file_type: str
    page: int | None = None
    sheet: str | None = None
    cell_range: str | None = None
    section: str | None = None
    archive: str | None = None
    image_path: str | None = None  # HWPX 안 이미지의 내부 경로 등(OCR 근거 추적용)
    ocr_confidence: float | None = None  # OCR chunk 의 평균 신뢰도
    bbox: list[float] | None = None  # OCR chunk 가 차지하는 영역 [x_min, y_min, x_max, y_max]


class Chunk(BaseModel):
    chunk_id: str
    text: str
    source: Source
    ocr_lines: list[dict] | None = None  # OCR 줄 단위 text·confidence·bbox·page_number·source_filename(좌표와 신뢰도 보존)


class Qualification(BaseModel):
    item: str
    description: str = ""
    applies_to: str = NOT_FOUND
    requirement_status: Status = "unclear"
    conditions: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"


class SubmissionDoc(BaseModel):
    document_name: str
    description: str = ""
    submission_stage: Stage = "unclear"
    requirement_status: Status = "unclear"
    submitted_by: Submitter = "unclear"
    submission_method: str = NOT_FOUND
    copies_or_format: str = NOT_FOUND
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"


class OtherCondition(BaseModel):
    """자격도 서류도 아닌 입찰·계약 조건(납품, 하자, 지체상금, 낙찰 방식 등)."""
    condition: str
    category: str = "other"
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"


class Contact(BaseModel):
    """공고에 문의처로 적힌 담당 부서·담당자. 값은 모두 원문에 적힌 그대로만 쓴다."""
    organization: str = NOT_FOUND
    name: str = NOT_FOUND
    phone: str = NOT_FOUND
    email: str = NOT_FOUND
    purpose: str = NOT_FOUND  # 무엇에 대한 문의처인지(계약, 시스템 문의 등)
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"

    def has_channel(self) -> bool:
        """전화번호나 이메일이 하나라도 있어야 문의처로 쓸 수 있다."""
        return self.phone != NOT_FOUND or self.email != NOT_FOUND


class ExtractionResult(BaseModel):
    qualifications: list[Qualification] = Field(default_factory=list)
    documents: list[SubmissionDoc] = Field(default_factory=list)
    other_conditions: list[OtherCondition] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)


def contact_keys(phone: str, email: str) -> set[str]:
    """전화번호는 숫자만, 이메일은 소문자로 맞춘 비교 키. 'not_found' 같은 빈 값은 키가 되지 않는다."""
    keys = set()
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 7:
        keys.add("tel:" + digits)
    if "@" in (email or ""):
        keys.add("mail:" + email.strip().lower())
    return keys


def contact_rows(contacts: list[Contact], loc: Callable[[str], str]) -> list[dict]:
    """화면용: 같은 전화번호·이메일의 문의처 레코드를 한 줄로 묶는다. 기관·담당자·번호·이메일·용도·근거·위치는 서로 다른 값을 모두 남긴다. 채점은 묶기 전 레코드로 한다."""
    groups: list[tuple[set[str], list[Contact]]] = []
    for c in contacts:
        keys = contact_keys(c.phone, c.email)
        hit = next((g for g in groups if keys and g[0] & keys), None)
        if hit:
            hit[0].update(keys)
            hit[1].append(c)
        else:
            groups.append((set(keys), [c]))

    def uniq(vals: list[str], norm: Callable[[str], str] = lambda v: v) -> list[str]:
        """비어 있거나 not_found 인 값은 빼고, 정규화한 값이 같은 것은 처음 나온 표기 하나만 남긴다."""
        seen: dict[str, str] = {}
        for v in vals:
            if v and v != NOT_FOUND:
                seen.setdefault(norm(v), v)
        return list(seen.values())

    digits = lambda v: re.sub(r"\D", "", v)  # noqa: E731
    rows = []
    for _, g in groups:
        orgs = uniq([c.organization for c in g])
        names = uniq([c.name for c in g])
        phones = uniq([c.phone for c in g], digits)
        emails = uniq([c.email for c in g], str.lower)
        rows.append({
            # 묶은 문의처의 기관·담당자·번호·이메일은 서로 다른 값을 모두 남기고, 화면용 문자열은 " / "로 잇는다
            "organizations": orgs, "organization": " / ".join(orgs) or NOT_FOUND,
            "names": names, "name": " / ".join(names) or NOT_FOUND,
            "phones": phones, "phone": " / ".join(phones) or NOT_FOUND,
            "emails": emails, "email": " / ".join(emails) or NOT_FOUND,
            "purpose": " / ".join(uniq([c.purpose for c in g])) or NOT_FOUND,
            "verification": "verified" if any(c.verification_status == "verified" for c in g) else g[0].verification_status,
            "quote": "\n".join(uniq([c.evidence_quote for c in g])),
            "location": ", ".join(uniq([loc(c.source_chunk_id) for c in g])),
            "count": len(g),
        })
    return rows
