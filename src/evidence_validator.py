# 근거 검증: LLM이 아니라 Python이 인용문·청크·파일명을 대조한다
import re

from src.schemas import Chunk, ExtractionResult


MIN_QUOTE = 8


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _ok(chunk_id: str, quote: str, by_id: dict[str, Chunk], files: set[str]) -> bool:
    chunk = by_id.get(chunk_id)
    if chunk is None or chunk.source.filename not in files or len(_norm(quote)) < MIN_QUOTE:
        return False
    return _norm(quote) in _norm(chunk.text)


def validate(result: ExtractionResult, chunks: list[Chunk], files: set[str]) -> ExtractionResult:
    by_id = {c.chunk_id: c for c in chunks}
    out = result.model_copy(deep=True)
    for item in [*out.qualifications, *out.documents, *out.other_conditions, *out.contacts]:
        ok = _ok(item.source_chunk_id, item.evidence_quote, by_id, files)
        item.verification_status = "verified" if ok else "failed"
    return out
