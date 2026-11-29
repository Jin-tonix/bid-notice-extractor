# 공통 데이터 모델: 청크, 추출 항목, 결과
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["required", "conditional", "recommended", "unclear"]
Verification = Literal["verified", "failed", "unchecked"]


class Source(BaseModel):
    filename: str
    file_type: str
    page: int | None = None
    sheet: str | None = None
    cell_range: str | None = None
    section: str | None = None
    archive: str | None = None


class Chunk(BaseModel):
    chunk_id: str
    text: str
    source: Source


class Qualification(BaseModel):
    item: str
    description: str = ""
    applies_to: str | None = None
    requirement_status: Status = "unclear"
    conditions: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"


class SubmissionDoc(BaseModel):
    document_name: str
    description: str = ""
    submission_stage: str | None = None
    requirement_status: Status = "unclear"
    submitted_by: str | None = None
    copies_or_format: str | None = None
    source_chunk_id: str
    evidence_quote: str
    verification_status: Verification = "unchecked"


class ExtractionResult(BaseModel):
    qualifications: list[Qualification] = Field(default_factory=list)
    documents: list[SubmissionDoc] = Field(default_factory=list)
