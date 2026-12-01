# 범용성 테스트: 공통 스키마, 프롬프트에 특정 공고 조건 하드코딩 금지, 정답셋은 평가에서만, 공고별 정답셋 연결
import json
from pathlib import Path

import pytest

from src.evaluator import evaluate, find_gold
from src.evidence_validator import validate
from src.decision_filter import QUESTION
from src.llm_extractor import SYSTEM_PROMPT
from src.retrieval import DEFAULT_QUERY
from src.schemas import Chunk, ExtractionResult, OtherCondition, Qualification, Source, SubmissionDoc

# 현재 테스트 공고에만 나오는 고유 조건·이름. 추출 프롬프트나 질의에 들어가면 안 된다.
NOTICE_SPECIFIC = ["소기업", "소상공인", "G2B", "청렴", "수의계약", "사업자등록증", "인감", "KIOST", "한국해양",
                   "노트북", "모니터", "태블릿", "R26BK", "나라장터", "물품내역서", "제품사양서", "거래명세서", "세금계산서"]


@pytest.mark.parametrize("text", [SYSTEM_PROMPT, DEFAULT_QUERY, QUESTION])
def test_prompts_and_queries_contain_no_notice_specific_terms(text):
    assert [w for w in NOTICE_SPECIFIC if w in text] == []


def test_prompt_defines_stage_submitter_and_unknown_handling_generically():
    for word in ("awardee", "contractor", "bid_submission", "awardee_only", "contract_execution",
                 "not_found", "unclear", "other_conditions"):
        assert word in SYSTEM_PROMPT


def test_common_schema_defaults_never_invent_values():
    d = SubmissionDoc(document_name="x", source_chunk_id="c", evidence_quote="q")
    assert d.submission_stage == "unclear" and d.submitted_by == "unclear"
    assert d.submission_method == "not_found" and d.copies_or_format == "not_found"
    q = Qualification(item="x", source_chunk_id="c", evidence_quote="q")
    assert q.applies_to == "not_found" and q.requirement_status == "unclear"
    assert ExtractionResult().other_conditions == []


def test_stage_values_are_restricted():
    with pytest.raises(Exception):
        SubmissionDoc(document_name="x", source_chunk_id="c", evidence_quote="q", submission_stage="after_delivery")


def test_other_conditions_get_evidence_validation():
    ch = Chunk(chunk_id="c1", text="납품이 늦으면 지체상금이 부과됩니다 입니다", source=Source(filename="a.pdf", file_type="pdf"))
    ok = OtherCondition(condition="지체상금", source_chunk_id="c1", evidence_quote="지체상금이 부과됩니다")
    bad = OtherCondition(condition="x", source_chunk_id="c1", evidence_quote="없는 문장 입니다 입니다")
    res = validate(ExtractionResult(other_conditions=[ok, bad]), [ch], {"a.pdf"})
    assert [c.verification_status for c in res.other_conditions] == ["verified", "failed"]


def _gold(stage="bid_submission", status="required"):
    return {"status": "reviewed", "notice_no": "N-1", "participation_requirements": [],
            "submission_documents": [{"id": "D1", "label": "a", "quote": "사업자 서류를 제출하여야 합니다",
                                      "requirement_status": status, "stage": stage}],
            "contract_documents": [], "other_conditions": []}


def _doc(stage, status):
    return SubmissionDoc(document_name="d", source_chunk_id="c", evidence_quote="사업자 서류를 제출하여야 합니다",
                         submission_stage=stage, requirement_status=status, verification_status="verified")


def test_stage_and_status_accuracy_are_reported_for_matched_documents():
    m = evaluate(_gold(), ExtractionResult(documents=[_doc("bid_submission", "required")]), [])
    assert m.stage_accuracy == 1.0 and m.status_accuracy == 1.0
    m2 = evaluate(_gold(), ExtractionResult(documents=[_doc("awardee_only", "conditional")]), [])
    assert m2.tp == 1 and m2.stage_accuracy == 0.0 and m2.status_accuracy == 0.0


def test_gold_is_found_per_notice_number(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"notice_no": "N-1"}), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps({"notice_no": "N-2"}), encoding="utf-8")
    assert find_gold("N-2-000", tmp_path).name == "b.json"  # 뒤에 붙는 차수 번호는 무시한다
    assert find_gold("N-9", tmp_path) is None  # 정답셋이 없는 새 공고는 정확도를 내지 않는다


def test_gold_of_another_notice_is_refused():
    with pytest.raises(ValueError):
        evaluate(_gold(), ExtractionResult(), [], notice_no="OTHER-7")


def test_prompt_asks_for_names_in_the_notice_language():
    assert "same language as the excerpts" in SYSTEM_PROMPT


def test_llm_schema_forces_a_choice_for_stage_submitter_and_status():
    from src.llm_extractor import _schema
    defs = _schema()["$defs"]
    assert {"requirement_status", "submission_stage", "submitted_by"} <= set(defs["SubmissionDoc"]["required"])
    assert "requirement_status" in defs["Qualification"]["required"]
    assert "verification_status" not in defs["SubmissionDoc"]["properties"]  # 검증 상태는 Python 만 정한다
