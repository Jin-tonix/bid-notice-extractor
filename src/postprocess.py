"""원문 문맥에 근거한 보수적 후처리."""
import re
from src.schemas import Chunk, ExtractionResult

CONDITIONAL_CUES = re.compile(
    r"해당\s*(?:시|하는\s*경우|되는\s*경우)|필요(?:한)?\s*경우|요청(?:하는|받은)?\s*경우|요청\s*할\s*수|"
    r"에\s*한하여|에\s*한해|미등록|미보유|등록하지\s*않은|보유하지\s*않은|"
    r"(?:다르|상이하|초과|미만|이상|이하)[가-힣]*\s*경우|(?:인|하는|하지\s*않는|없는)\s*경우|"
    r"\bif\s+applicable\b|\bwhen\s+requested\b|\bwhen\s+necessary\b|\bonly\s+if\b|\bonly\s+for\b|\bwhere\s+applicable\b",
    re.IGNORECASE,
)
CONTRACTOR_CUES = re.compile(r"계약상대자|계약자|납품업체|공급자|\bcontractor\b|\bsupplier\b", re.IGNORECASE)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _context(item, by_id: dict[str, Chunk]) -> str:
    chunk = by_id.get(item.source_chunk_id)
    if chunk is None:
        return item.evidence_quote
    text = chunk.text
    quote = _norm(item.evidence_quote)
    normalized = _norm(text)
    pos = normalized.find(quote) if quote else -1
    if pos < 0:
        return item.evidence_quote
    offsets = [i for i, char in enumerate(text) if not char.isspace()]
    raw_start = offsets[pos]
    raw_end = offsets[min(len(offsets) - 1, pos + len(quote) - 1)] + 1
    return text[max(0, raw_start - 120):min(len(text), raw_end + 120)]


def normalize_result(result: ExtractionResult, chunks: list[Chunk]) -> ExtractionResult:
    """근거 문맥에서 확인된 조건 단서만 반영하고 제출 주체를 일관되게 정리한다."""
    out = result.model_copy(deep=True)
    by_id = {chunk.chunk_id: chunk for chunk in chunks}

    for item in out.qualifications:
        if item.requirement_status != "recommended" and CONDITIONAL_CUES.search(_context(item, by_id)):
            item.requirement_status = "conditional"

    for item in out.documents:
        context = _context(item, by_id)
        if item.requirement_status != "recommended" and CONDITIONAL_CUES.search(context):
            item.requirement_status = "conditional"
        if item.submission_stage == "bid_submission":
            item.submitted_by = "bidder"
        elif item.submission_stage == "awardee_only":
            item.submitted_by = "awardee"
        elif item.submission_stage == "contract_execution":
            if CONTRACTOR_CUES.search(context):
                item.submitted_by = "contractor"
            elif item.submitted_by == "bidder":
                item.submitted_by = "unclear"
    return out
