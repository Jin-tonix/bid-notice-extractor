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
