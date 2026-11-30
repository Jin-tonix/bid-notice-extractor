"""원문 인용 안의 단서만 사용해 보수적으로 상태와 제출 주체를 정리한다."""
import re

from src.schemas import Chunk, ExtractionResult

CONDITIONAL_CUES = re.compile(
    r"해당\s*(?:시|하는\s*경우|되는\s*경우)|필요(?:한)?\s*경우|요청(?:하는|받은)?\s*경우|요청\s*할\s*수|"
    r"에\s*한하여|에\s*한해|미등록|미보유|등록하지\s*않은|보유하지\s*않은|"
    r"(?:다르|상이하|초과|미만|이상|이하)[가-힣]*\s*경우|(?:인|한|하는|하지\s*않는|없는)\s*경우|"
    r"\bif\s+applicable\b|\bwhen\s+requested\b|\bwhen\s+necessary\b|\bonly\s+if\b|\bonly\s+for\b|\bwhere\s+applicable\b",
    re.IGNORECASE,
)
CONTRACTOR_CUES = re.compile(
    r"계약상대자|계약자|납품업체|공급자|\bcontractor\b|\bsupplier\b",
    re.IGNORECASE,
)


def normalize_result(result: ExtractionResult, _chunks: list[Chunk]) -> ExtractionResult:
    """각 항목의 증거 문구에 있는 단서만 반영한다. 인접 문장으로 추론하지 않는다."""
    out = result.model_copy(deep=True)

    for item in out.qualifications:
        if item.requirement_status != "recommended" and CONDITIONAL_CUES.search(item.evidence_quote):
            item.requirement_status = "conditional"

    for item in out.documents:
        evidence = item.evidence_quote
        if item.requirement_status != "recommended" and CONDITIONAL_CUES.search(evidence):
            item.requirement_status = "conditional"

        if item.submission_stage == "bid_submission":
            item.submitted_by = "bidder"
        elif item.submission_stage == "awardee_only":
            item.submitted_by = "awardee"
        elif item.submission_stage == "contract_execution":
            if CONTRACTOR_CUES.search(evidence):
                item.submitted_by = "contractor"
            elif item.submitted_by == "bidder":
                item.submitted_by = "unclear"
    return out
