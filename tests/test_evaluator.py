# 평가기 테스트: 손으로 만든 작은 정답/예측
import pytest

from src.evaluator import evaluate
from src.schemas import Chunk, ExtractionResult, Qualification, Source, SubmissionDoc


def _gold(status="reviewed"):
    g = lambda q: {"label": q, "quote": q, "requirement_status": "required"}  # noqa: E731
    return {"status": status,
            "qualifications": [g("소기업 확인서를 소지한 업체"), g("우수 조달제품 납품 업체")],
            "documents": [g("사업자등록증 사본")],
            "uncertain": [{"label": "u", "quote": "납품가능금액을 확인하고 입찰"}]}


def _q(quote, v="verified"):
    return Qualification(item=quote, source_chunk_id="c", evidence_quote=quote, verification_status=v)


def _chunk(text):
    return Chunk(chunk_id="c", text=text, source=Source(filename="a.pdf", file_type="pdf"))


def test_precision_recall_with_one_extra():
    res = ExtractionResult(
        qualifications=[_q("소기업 확인서를 소지한 업체"), _q("전혀 다른 내용의 문장 하나")],
        documents=[SubmissionDoc(document_name="d", source_chunk_id="c", evidence_quote="사업자등록증 사본",
                                 verification_status="verified")])
    m = evaluate(_gold(), res, [_chunk("소기업 확인서를 소지한 업체 우수 조달제품 납품 업체 사업자등록증 사본")])
    assert m.tp == 2 and m.n_gold == 3
    assert m.precision == pytest.approx(2 / 3) and m.recall == pytest.approx(2 / 3)
    assert m.candidate_recall == 1.0


def test_one_prediction_cannot_match_two_gold_items():
    gold = _gold()
    gold["qualifications"] = [{"label": "a", "quote": "사업자등록증 사본"}, {"label": "b", "quote": "인감증명서"}]
    gold["documents"] = []
    res = ExtractionResult(qualifications=[_q("사업자등록증 사본, 법인 인감증명서")])
    assert evaluate(gold, res, []).tp == 1


def test_uncertain_match_is_not_penalised():
    res = ExtractionResult(qualifications=[_q("납품가능금액을 확인하고 입찰")])
    m = evaluate(_gold(), res, [])
    assert m.fp == 0 and m.tp == 0


def test_evidence_accuracy_counts_verified_share():
    res = ExtractionResult(qualifications=[_q("소기업 확인서를 소지한 업체"), _q("가짜 인용문 가짜 인용문", "failed")])
    assert evaluate(_gold(), res, []).evidence_accuracy == 0.5


def test_draft_gold_refused():
    with pytest.raises(ValueError):
        evaluate(_gold("draft"), ExtractionResult(), [])
