# 문의처 추출: 스키마·근거 검증·채점
from src.evaluator import evaluate
from src.evidence_validator import validate
from src.schemas import Chunk, Contact, ExtractionResult, Source

TEXT = "견적요청 공고 한국해양과학기술원 구매자산실 홍길동 / TEL)051-000-1234, hong@example.ac.kr"


def _chunk():
    return Chunk(chunk_id="c1", text=TEXT, source=Source(filename="a.pdf", file_type="pdf"))


def _contact(quote="TEL)051-000-1234, hong@example.ac.kr", phone="051-000-1234", email="hong@example.ac.kr"):
    return Contact(organization="구매자산실", name="홍길동", phone=phone, email=email,
                   source_chunk_id="c1", evidence_quote=quote)


def test_contact_defaults_to_not_found():
    c = Contact(source_chunk_id="c1", evidence_quote="x")
    assert c.name == c.phone == c.email == "not_found"


def test_validator_checks_contact_quote():
    res = ExtractionResult(contacts=[_contact(), _contact(quote="원문에 없는 전화 051-999-9999")])
    out = validate(res, [_chunk()], {"a.pdf"})
    assert [c.verification_status for c in out.contacts] == ["verified", "failed"]


def _gold():
    return {"status": "reviewed", "participation_requirements": [], "submission_documents": [],
            "contacts": [{"id": "C1", "phone": "051-000-1234", "email": "hong@example.ac.kr", "quote": "TEL)051-000-1234"},
                         {"id": "C2", "phone": "1588-0800", "quote": "콜센터(1588-0800)"}]}


def test_contact_metrics_match_by_phone_or_email_digits():
    res = validate(ExtractionResult(contacts=[_contact(phone="051 000 1234", email="not_found")]), [_chunk()], {"a.pdf"})
    m = evaluate(_gold(), res, [])
    assert (m.contact_tp, m.contact_n_gold, m.contact_n_pred) == (1, 2, 1)
    assert m.contact_recall == 0.5 and m.contact_precision == 1.0


def test_unverified_contact_does_not_count_and_no_gold_gives_none():
    res = ExtractionResult(contacts=[_contact()])  # unchecked
    assert evaluate(_gold(), res, []).contact_tp == 0
    g = _gold(); del g["contacts"]
    assert evaluate(g, res, []).contact_recall is None


def test_contact_without_phone_or_email_is_dropped_on_merge():
    from src.llm_extractor import keep_contacts
    kept = keep_contacts([_contact(), Contact(organization="원장", source_chunk_id="c1", evidence_quote="한국해양과학기술원장"),
                          Contact(name="홍길동", phone="not_found", email="not_found", source_chunk_id="c1", evidence_quote="신청인 홍길동")])
    assert [c.name for c in kept] == ["홍길동"] and kept[0].phone == "051-000-1234"


def test_duplicate_prediction_of_same_gold_is_not_counted_twice():
    res = validate(ExtractionResult(contacts=[_contact(), _contact(), _contact(phone="02-111-2222", email="not_found")]),
                   [_chunk()], {"a.pdf"})
    m = evaluate(_gold(), res, [])
    # 두 번째 예측은 K1 중복이라 제외, 세 번째는 정답에 없는 번호라 오답
    assert (m.contact_tp, m.contact_n_pred) == (1, 2)
    assert m.contact_tp <= m.contact_n_gold and m.contact_precision == 0.5
