# 근거 검증기 테스트
from src.evidence_validator import validate
from src.schemas import Chunk, ExtractionResult, Qualification, Source, SubmissionDoc

CH = Chunk(chunk_id="c1", text="나. 소기업 확인서를 소지한  업체이어야 합니다.",
           source=Source(filename="a.pdf", file_type="pdf", page=2))


def _q(cid="c1", quote="소기업 확인서를 소지한 업체"):
    return Qualification(item="x", source_chunk_id=cid, evidence_quote=quote)


def test_quote_present_is_verified_ignoring_whitespace():
    res = validate(ExtractionResult(qualifications=[_q()]), [CH], {"a.pdf"})
    assert res.qualifications[0].verification_status == "verified"


def test_altered_quote_fails():
    res = validate(ExtractionResult(qualifications=[_q(quote="소기업 확인서를 소지하지 않은 업체")]), [CH], {"a.pdf"})
    assert res.qualifications[0].verification_status == "failed"


def test_unknown_chunk_fails():
    res = validate(ExtractionResult(qualifications=[_q(cid="zzz")]), [CH], {"a.pdf"})
    assert res.qualifications[0].verification_status == "failed"


def test_filename_not_collected_fails():
    res = validate(ExtractionResult(qualifications=[_q()]), [CH], {"other.pdf"})
    assert res.qualifications[0].verification_status == "failed"


def test_documents_are_validated_too():
    d = SubmissionDoc(document_name="d", source_chunk_id="c1", evidence_quote="없는 문장")
    res = validate(ExtractionResult(documents=[d]), [CH], {"a.pdf"})
    assert res.documents[0].verification_status == "failed"


_ELL = Chunk(chunk_id="c2", text="가. 조달청 입찰참가자격 미등록업체는 국가종합전자조달 안내에 따라 먼저 전자입찰시스템에 이용자 등록을 하여야 합니다. 나. 기타.",
             source=Source(filename="a.pdf", file_type="pdf", page=2))


def test_quote_joined_with_ellipsis_is_verified_when_every_piece_is_in_source():
    q = _q(cid="c2", quote="조달청 입찰참가자격 미등록업체는...전자입찰시스템에 이용자 등록을 하여야 합니다.")
    item = validate(ExtractionResult(qualifications=[q]), [_ELL], {"a.pdf"}).qualifications[0]
    assert item.verification_status == "verified"
    assert "..." not in item.evidence_quote and item.evidence_quote in _ELL.text  # 연속된 원문 구절로 교체


def test_ellipsis_quote_with_a_made_up_piece_still_fails():
    q = _q(cid="c2", quote="조달청 입찰참가자격 미등록업체는...지어낸 문장을 반드시 제출해야 합니다.")
    assert validate(ExtractionResult(qualifications=[q]), [_ELL], {"a.pdf"}).qualifications[0].verification_status == "failed"


def test_ellipsis_quote_with_pieces_out_of_order_fails():
    q = _q(cid="c2", quote="전자입찰시스템에 이용자 등록을 하여야 합니다...조달청 입찰참가자격 미등록업체는")
    assert validate(ExtractionResult(qualifications=[q]), [_ELL], {"a.pdf"}).qualifications[0].verification_status == "failed"


def test_punctuation_and_spacing_differences_are_ignored():
    ch = Chunk(chunk_id="c3", text="입찰자는 청렴계약서를 제출해야 함. 다만, 전자입찰의 경우 갈음함(※ 참고).",
               source=Source(filename="a.pdf", file_type="pdf", page=3))
    q = _q(cid="c3", quote="입찰자는 청렴계약서를 제출해야함 다만 전자입찰의 경우 갈음함")
    assert validate(ExtractionResult(qualifications=[q]), [ch], {"a.pdf"}).qualifications[0].verification_status == "verified"


def test_changed_digits_still_fail_even_if_punctuation_ignored():
    ch = Chunk(chunk_id="c4", text="낙찰자는 낙찰통보를 받은 후 7일 이내에 계약을 체결해야 함.",
               source=Source(filename="a.pdf", file_type="pdf", page=3))
    q = _q(cid="c4", quote="낙찰자는 낙찰통보를 받은 후 9일 이내에 계약을 체결해야 함")
    assert validate(ExtractionResult(qualifications=[q]), [ch], {"a.pdf"}).qualifications[0].verification_status == "failed"


def test_ellipsis_quote_with_one_altered_piece_recovers_from_long_match():
    from src.evidence_validator import _canonical_quote
    src = ("나. 제품사양서 상의 제조사 및 모델명은 참고용이며, 견적서 제출자가 공급하고자 하는 물품의 규격·품질 등이 참고용 모델보다 "
           "동등 이상인 경우 견적서 제출자는 이를 객관적으로 입증할 수 있는 자료(가격 및 성능 등 증빙서류 등)을 반드시 제출해야 합니다.")
    q = ("제품사양서 상의 제조사 및 모델명은 참고용이며, 견적서 제출자가 공급하고자 하는 물품의 규격·품질 등이 참고용 모델보다 동등 이상인 경우 "
         "견적서 제출자는 이를 객관적으로 입증할 수 있는 자료...를 반드시 제출해야 합니다.")
    quote, method = _canonical_quote(q, src)
    assert method == "recovered" and quote in src


def test_ellipsis_quote_with_unrelated_pieces_still_fails():
    from src.evidence_validator import _canonical_quote
    src = "입찰 참가자격은 소기업 또는 소상공인으로서 확인서를 소지한 업체이어야 합니다."
    q = "국가를 당사자로 하는 계약에 관한 법률...전혀 다른 내용의 문장입니다 여기에는 없음"
    assert _canonical_quote(q, src)[1] == "failed"


_P3 = Chunk(chunk_id="p3", text="가. 계약상대자는 납품기한까지 검수부서에서 직접 검수를 받은 후 지정한 장소에 직접 납품 및 설치해야 합니다.",
            source=Source(filename="a.pdf", file_type="pdf", page=3))
_P4 = Chunk(chunk_id="p4", text="바. 필요한 경우 계약이행증권 또는 하자이행 보증보험증권을 발급받아 제출하여야 합니다.",
            source=Source(filename="a.pdf", file_type="pdf", page=4))


def test_quote_in_other_chunk_is_relocated_not_rejected():
    q = Qualification(item="x", source_chunk_id="p4", evidence_quote="계약상대자는 납품기한까지 검수부서에서 직접 검수를 받은 후")
    res = validate(ExtractionResult(qualifications=[q]), [_P3, _P4], {"a.pdf"})
    got = res.qualifications[0]
    assert got.verification_status == "verified" and got.source_chunk_id == "p3"


def test_quote_missing_everywhere_still_fails_and_keeps_chunk():
    q = Qualification(item="x", source_chunk_id="p4", evidence_quote="원문 어디에도 없는 전혀 다른 문장입니다")
    res = validate(ExtractionResult(qualifications=[q]), [_P3, _P4], {"a.pdf"})
    got = res.qualifications[0]
    assert got.verification_status == "failed" and got.source_chunk_id == "p4"


def test_relocation_ignores_chunks_from_files_not_collected():
    other = Chunk(chunk_id="x1", text=_P3.text, source=Source(filename="other.pdf", file_type="pdf", page=1))
    q = Qualification(item="x", source_chunk_id="p4", evidence_quote="계약상대자는 납품기한까지 검수부서에서 직접 검수를 받은 후")
    res = validate(ExtractionResult(qualifications=[q]), [other, _P4], {"a.pdf"})
    assert res.qualifications[0].verification_status == "failed"
