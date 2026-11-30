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


def test_group_contacts_merges_same_phone_and_keeps_purposes_and_quotes():
    from src.schemas import contact_rows
    a = Contact(organization="조달청 전자입찰 콜센터", phone="1588-0800", purpose="전산장비 문의",
                source_chunk_id="p5a", evidence_quote="이 1588-0800)로 문의", verification_status="verified")
    b = Contact(organization="조달청 전자조달 콜센터", phone="1588 0800", purpose="전자입찰시스템 안내",
                source_chunk_id="p5b", evidence_quote="콜센터(1588-0800)로 문의", verification_status="verified")
    c = Contact(organization="감사부", phone="051-664-3014", purpose="부당한 요구 신고",
                source_chunk_id="p5c", evidence_quote="감사부(051-664-3014)", verification_status="verified")
    rows = contact_rows([a, b, c], lambda cid: f"공고문 PDF p.5 ({cid})")
    assert len(rows) == 2
    r = rows[0]
    assert r["phone"] == "1588-0800" and r["count"] == 2
    assert "전산장비 문의" in r["purpose"] and "전자입찰시스템 안내" in r["purpose"]
    assert "이 1588-0800)로 문의" in r["quote"] and "콜센터(1588-0800)로 문의" in r["quote"]
    assert rows[1]["organization"] == "감사부" and rows[1]["count"] == 1


def test_contact_without_any_key_stays_its_own_row():
    from src.schemas import contact_rows
    x = Contact(organization="A", source_chunk_id="c", evidence_quote="a")
    y = Contact(organization="B", source_chunk_id="c", evidence_quote="b")
    assert len(contact_rows([x, y], lambda cid: "")) == 2


def test_merged_card_keeps_every_distinct_organization_and_drops_repeats():
    from src.schemas import contact_rows
    mk = lambda org, cid, q: Contact(organization=org, phone="1588-0800", purpose=f"{org} 용도",  # noqa: E731
                                     source_chunk_id=cid, evidence_quote=q, verification_status="verified")
    rows = contact_rows([mk("조달청 전자입찰 콜센터", "a", "인용A" + "x" * 8),
                         mk("조달청 전자조달 콜센터", "b", "인용B" + "x" * 8),
                         mk("조달청 전자입찰 콜센터", "c", "인용C" + "x" * 8)], lambda cid: f"p.5-{cid}")
    assert len(rows) == 1
    r = rows[0]
    assert r["organizations"] == ["조달청 전자입찰 콜센터", "조달청 전자조달 콜센터"]  # 중복은 한 번만, 순서는 처음 나온 대로
    assert r["organization"] == "조달청 전자입찰 콜센터 / 조달청 전자조달 콜센터"  # 화면에 그대로 쓰는 문자열
    assert r["count"] == 3 and r["purpose"].count("/") == 1  # 용도 2종(전자입찰 용도가 두 번 나와 하나로 합쳐짐)
    assert all(q in r["quote"] for q in ("인용A", "인용B", "인용C")) and r["location"].count(",") == 2


def test_merged_card_keeps_distinct_names_and_emails_too():
    from src.schemas import contact_rows
    a = Contact(name="홍길동", phone="051-000-1234", email="a@example.ac.kr", source_chunk_id="c", evidence_quote="a" * 9)
    b = Contact(name="김철수", phone="051 000 1234", email="B@example.ac.kr", source_chunk_id="c", evidence_quote="b" * 9)
    r = contact_rows([a, b], lambda cid: "")[0]
    assert r["names"] == ["홍길동", "김철수"] and r["emails"] == ["a@example.ac.kr", "B@example.ac.kr"]
    assert r["phones"] == ["051-000-1234"]  # 표기만 다른 같은 번호는 하나


def _gold_same_phone(n):
    return {"status": "reviewed", "participation_requirements": [], "submission_documents": [],
            "contacts": [{"id": f"K{i}", "purpose": f"목적{i}", "phone": "1588-0800", "quote": "x"} for i in range(n)]}


def _preds_same_phone(n, purposes=None):
    return ExtractionResult(contacts=[
        Contact(phone="1588-0800", purpose=(purposes or [f"p{i}" for i in range(n)])[i], source_chunk_id="c1",
                evidence_quote=TEXT[:20], verification_status="verified") for i in range(n)])


def test_two_gold_with_same_phone_one_prediction_matches_only_one():
    m = evaluate(_gold_same_phone(2), _preds_same_phone(1), [])
    assert (m.contact_tp, m.contact_n_gold, m.contact_n_pred) == (1, 2, 1)
    assert m.contact_recall == 0.5 and m.contact_precision == 1.0


def test_two_gold_with_same_phone_two_predictions_both_match_without_checking_purpose():
    # 현재 동작: 번호가 같으면 목적이 달라도 맞는 것으로 센다(문의 목적은 비교하지 않는다)
    m = evaluate(_gold_same_phone(2), _preds_same_phone(2, ["전혀 다른 목적", "또 다른 목적"]), [])
    assert (m.contact_tp, m.contact_n_pred) == (2, 2)
    assert m.contact_recall == 1.0 and m.contact_precision == 1.0
