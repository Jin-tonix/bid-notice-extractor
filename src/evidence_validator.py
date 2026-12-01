# 근거 검증: LLM 인용을 원문과 대조하고, 검증 가능한 경우 짧은 원문 구절로 교체한다.
import re
from difflib import SequenceMatcher
from src.schemas import Chunk, Contact, ExtractionResult

MIN_QUOTE = 8
MAX_QUOTE_CHARS = 60
MIN_RECOVERED_MATCH = 32


def _norm(s: str) -> str:
    # 공백과 문장부호 차이는 무시하고 글자·숫자만 비교한다(모델이 띄어쓰기·마침표를 바꿔 인용해도 내용이 같으면 통과)
    return "".join(ch for ch in s if ch.isalnum())


def _normalized_with_offsets(text: str) -> tuple[str, list[int]]:
    chars, offsets = [], []
    for idx, char in enumerate(text):
        if char.isalnum():
            chars.append(char)
            offsets.append(idx)
    return "".join(chars), offsets


def _source_excerpt(text: str, offsets: list[int], start: int, end: int) -> str:
    if start < 0 or end <= start or end > len(offsets):
        return ""
    raw_start = offsets[start]
    raw_end = min(offsets[end - 1] + 1, raw_start + MAX_QUOTE_CHARS)
    excerpt = text[raw_start:raw_end].strip()
    return excerpt if len(_norm(excerpt)) >= MIN_QUOTE else ""


def _canonical_quote(quote: str, source_text: str, anchors: list[str] | None = None) -> tuple[str, str]:
    q_norm = _norm(quote)
    source_norm, offsets = _normalized_with_offsets(source_text)
    if len(q_norm) < MIN_QUOTE or not source_norm:
        return quote, "failed"

    # 연락처는 전화번호/이메일 자체가 인용문과 원문 양쪽에 있어야 한다.
    if anchors:
        for anchor in anchors:
            a_norm = _norm(anchor)
            if not a_norm or a_norm not in q_norm:
                continue
            a_pos = source_norm.find(a_norm)
            if a_pos < 0:
                continue
            method = "exact" if quote in source_text else ("normalized" if q_norm in source_norm else "recovered")
            start = max(0, a_pos - 24)
            end = min(len(source_norm), start + MAX_QUOTE_CHARS)
            if end < a_pos + len(a_norm):
                start = max(0, a_pos + len(a_norm) - MAX_QUOTE_CHARS)
                end = min(len(source_norm), start + MAX_QUOTE_CHARS)
            excerpt = _source_excerpt(source_text, offsets, start, end)
            if excerpt and a_norm in _norm(excerpt):
                return excerpt, method
        return quote, "failed"

    pos = source_norm.find(q_norm)
    if pos >= 0:
        method = "exact" if quote in source_text else "normalized"
        end = min(len(source_norm), pos + min(len(q_norm), MAX_QUOTE_CHARS))
        excerpt = _source_excerpt(source_text, offsets, pos, end)
        return (excerpt, method) if excerpt else (quote, "failed")

    # 모델이 두 구절을 '...' 로 이어 인용한 경우: 조각이 모두 원문에 순서대로 있어야 하고, 가장 긴 조각의 원문 구절로 바꾼다.
    pieces = [_norm(p) for p in re.split(r"\.{2,}|…", quote)]
    pieces = [p for p in pieces if p]
    if len(pieces) > 1 and all(len(p) >= MIN_QUOTE for p in pieces):
        cursor, spans = 0, []
        for p in pieces:
            at = source_norm.find(p, cursor)
            if at < 0:
                break
            spans.append((at, at + len(p)))
            cursor = at + len(p)
        else:
            a, b = max(spans, key=lambda sp: sp[1] - sp[0])
            excerpt = _source_excerpt(source_text, offsets, a, min(b, a + MAX_QUOTE_CHARS))
            return (excerpt, "recovered") if excerpt else (quote, "failed")
        # 조각 하나가 원문과 조금 달라도(예: 생략한 괄호 때문에 '을'이 '를'로 바뀐 경우) 곧바로 실패로 두지 않고,
        # 아래의 32자 이상 연속 일치 복구로 넘긴다. 최종 인용은 항상 원문에서 잘라 온 구절이다.

    # 표현이 일부 달라도 32자 이상 연속으로 원문과 일치하는 구절만 복구한다.
    match = SequenceMatcher(None, q_norm, source_norm, autojunk=False).find_longest_match(
        0, len(q_norm), 0, len(source_norm)
    )
    required = max(MIN_RECOVERED_MATCH, min(48, int(min(len(q_norm), MAX_QUOTE_CHARS) * 0.55)))
    if match.size < required:
        return quote, "failed"
    end = min(len(source_norm), match.b + min(match.size, MAX_QUOTE_CHARS))
    excerpt = _source_excerpt(source_text, offsets, match.b, end)
    return (excerpt, "recovered") if excerpt else (quote, "failed")


def _ok(chunk_id: str, quote: str, by_id: dict[str, Chunk], files: set[str]) -> bool:
    chunk = by_id.get(chunk_id)
    if chunk is None or chunk.source.filename not in files or len(_norm(quote)) < MIN_QUOTE:
        return False
    return _norm(quote) in _norm(chunk.text)


def validate(result: ExtractionResult, chunks: list[Chunk], files: set[str]) -> ExtractionResult:
    """원문에서 확인되는 짧은 구절로 정리한 뒤 청크·파일 출처를 검증한다."""
    by_id = {c.chunk_id: c for c in chunks}
    out = result.model_copy(deep=True)
    for item in [*out.qualifications, *out.documents, *out.other_conditions, *out.contacts]:
        chunk = by_id.get(item.source_chunk_id)
        if chunk is None or chunk.source.filename not in files:
            item.evidence_match = "failed"
            item.verification_status = "failed"
            continue
        anchors = [item.phone, item.email] if isinstance(item, Contact) else None
        quote, match_type = _canonical_quote(item.evidence_quote, chunk.text, anchors)
        item.evidence_match = match_type
        if match_type != "failed":
            item.evidence_quote = quote
        ok = _ok(item.source_chunk_id, item.evidence_quote, by_id, files)
        if not ok and not isinstance(item, Contact):
            ok = _relocate(item, chunks, files)  # 모델이 인용은 맞게 썼는데 조각(쪽) 번호만 잘못 적은 경우
        item.verification_status = "verified" if ok else "failed"
        if not ok:
            item.evidence_match = "failed"
    return out


def _relocate(item, chunks: list[Chunk], files: set[str]) -> bool:
    """인용이 지정한 조각에는 없지만 수집한 다른 조각에 원문 그대로(공백·문장부호 차이만) 있으면 출처를 그 조각으로 바로잡는다.
    인용이 원문에 있는 경우에만 바꾸므로, 없는 문장을 인정하지는 않는다."""
    original = item.evidence_quote
    for c in chunks:
        if c.chunk_id == item.source_chunk_id or c.source.filename not in files:
            continue
        quote, method = _canonical_quote(original, c.text)
        if method in ("exact", "normalized") and _norm(quote) and _norm(quote) in _norm(c.text):
            item.source_chunk_id = c.chunk_id
            item.evidence_quote = quote
            item.evidence_match = method
            return True
    return False
