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
