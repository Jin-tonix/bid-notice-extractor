# 최종 리뷰 지적사항 재현 테스트 (먼저 실패해야 한다)
import json
import zipfile
from unittest.mock import MagicMock, patch

import pytest

from src import pipeline as P
from src.downloader import download_all
from src.evaluator import evaluate
from src.evidence_validator import validate
from src.collector.models import AttachmentLink
from src.llm_extractor import LLMStats
from src.schemas import Chunk, ExtractionResult, Qualification, Source
from src.ziputil import extract_zip


def _chunk(cid="c1", text="소기업 확인서를 소지한 업체이어야 합니다."):
    return Chunk(chunk_id=cid, text=text, source=Source(filename="a.pdf", file_type="pdf"))


def test_failed_llm_call_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    bad = (ExtractionResult(), LLMStats(calls=3, errors=["ValueError (attempt 3)"]))
    with patch("src.pipeline.extract", return_value=bad) as ex:
        P.extract_per_chunk([_chunk()], "t")
        P.extract_per_chunk([_chunk()], "t")
    assert ex.call_count == 2  # 실패는 캐시하지 않고 다시 시도한다


def test_corrupt_cache_is_a_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    c = _chunk()
    p = P._cache_path("qwen3:1.7b", c, "t")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{broken", encoding="utf-8")
    with patch("src.pipeline.extract", return_value=(ExtractionResult(), LLMStats())) as ex:
        P.extract_per_chunk([c], "t")
    assert ex.call_count == 1


def test_cache_key_changes_with_prompt_and_title():
    c = _chunk()
    a = P._cache_path("m", c, "title A")
    assert a != P._cache_path("m", c, "title B")
    with patch("src.pipeline.SYSTEM_PROMPT", "other prompt"):
        assert a != P._cache_path("m", c, "title A")


def _resp(ctype, body):
    r = MagicMock()
    r.status_code = 200
    r.headers = {"content-type": ctype}
    r.content = body
    return r


def test_html_body_with_binary_content_type_rejected(tmp_path):
    link = AttachmentLink(name="a.zip", url="http://x/a")
    with patch("src.downloader.safe_get", return_value=_resp("application/octet-stream", b"<html>error</html>")):
        res = download_all([link], tmp_path)
    assert res[0].path is None and res[0].error


def test_cached_html_file_is_not_trusted(tmp_path):
    (tmp_path / "a.zip").write_bytes(b"<html>old error</html>")
    link = AttachmentLink(name="a.zip", url="http://x/a")
    with patch("src.downloader.safe_get", return_value=_resp("application/zip", b"PK\x03\x04rest")):
        res = download_all([link], tmp_path)
    assert res[0].path is not None and res[0].path.read_bytes().startswith(b"PK")


def test_path_in_link_name_is_sanitized(tmp_path):
    link = AttachmentLink(name="../../evil.pdf", url="http://x/a")
    with patch("src.downloader.safe_get", return_value=_resp("application/pdf", b"%PDF-1")):
        res = download_all([link], tmp_path / "raw")
    assert res[0].path is not None and (tmp_path / "raw") in res[0].path.parents


def test_bad_zip_is_a_warning_not_a_crash(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"PK\x03\x04not really a zip")
    with pytest.raises(ValueError):
        extract_zip(p, tmp_path / "out")


def test_utf8_zip_names_without_flag_decoded_first(tmp_path):
    name = "견적서.pdf"
    raw = name.encode("utf-8")
    p = tmp_path / "u.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("A" * len(raw), b"x")
    p.write_bytes(p.read_bytes().replace(b"A" * len(raw), raw))
    assert [q.name for q in extract_zip(p, tmp_path / "out")] == [name]


def test_verified_required_for_true_positive():
    gold = {"status": "reviewed", "qualifications": [{"label": "a", "quote": "소기업 확인서를 소지한 업체"}],
            "documents": [], "uncertain": []}
    q = Qualification(item="x", source_chunk_id="c1", evidence_quote="소기업 확인서를 소지한 업체",
                      verification_status="failed")
    m = evaluate(gold, ExtractionResult(qualifications=[q]), [])
    assert m.tp == 0


def test_validator_rejects_very_short_quote():
    ch = _chunk(text="가 나 다 라 마 바 사")
    q = Qualification(item="x", source_chunk_id="c1", evidence_quote="가")
    res = validate(ExtractionResult(qualifications=[q]), [ch], {"a.pdf"})
    assert res.qualifications[0].verification_status == "failed"


def test_per_chunk_mode_forces_source_chunk_id(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    q = Qualification(item="x", source_chunk_id="invented", evidence_quote="소기업 확인서를 소지한 업체")
    with patch("src.pipeline.extract", return_value=(ExtractionResult(qualifications=[q]), LLMStats())):
        res, _ = P.extract_per_chunk([_chunk("real")], "t")
    assert res.qualifications[0].source_chunk_id == "real"


# Regression tests: source evidence grounding and conditional-stage handling.
def test_long_quote_is_shortened_to_an_exact_source_excerpt():
    from src.evidence_validator import validate
    from src.schemas import Chunk, ExtractionResult, Source, SubmissionDoc
    text = "가. 계약상대자는 거래명세서 및 세금계산서를 각 제품별로 발급하여야 합니다."
    chunk = Chunk(chunk_id="c1", text=text, source=Source(filename="a.pdf", file_type="pdf", page=4))
    result = validate(ExtractionResult(documents=[SubmissionDoc(
        document_name="거래명세서", source_chunk_id="c1", evidence_quote=text
    )]), [chunk], {"a.pdf"})
    item = result.documents[0]
    assert item.verification_status == "verified"
    assert item.evidence_match in {"exact", "normalized"}
    assert len(item.evidence_quote) <= 60 and item.evidence_quote in text


def test_quote_with_minor_wording_difference_recovers_only_a_long_source_span():
    from src.evidence_validator import validate
    from src.schemas import Chunk, ExtractionResult, Source, SubmissionDoc
    text = "견적서 제출자가 공급하려는 물품의 규격과 품질이 참고 모델보다 동등 이상이면 객관적 증빙자료를 제출해야 합니다."
    chunk = Chunk(chunk_id="c1", text=text, source=Source(filename="a.pdf", file_type="pdf", page=3))
    altered = "견적서 제출자가 공급하고자 하는 물품의 규격과 품질이 참고 모델보다 동등 이상이면 객관적 증빙자료를 제출해야 합니다."
    result = validate(ExtractionResult(documents=[SubmissionDoc(
        document_name="증빙자료", source_chunk_id="c1", evidence_quote=altered
    )]), [chunk], {"a.pdf"})
    item = result.documents[0]
    assert item.verification_status == "verified"
    assert item.evidence_match == "recovered"
    assert item.evidence_quote in text and len(item.evidence_quote) <= 60


def test_short_common_overlap_is_not_recovered():
    from src.evidence_validator import validate
    from src.schemas import Chunk, ExtractionResult, Source, SubmissionDoc
    text = "입찰자는 정해진 기한 안에 서류를 제출하여야 합니다."
    chunk = Chunk(chunk_id="c1", text=text, source=Source(filename="a.pdf", file_type="pdf", page=1))
    result = validate(ExtractionResult(documents=[SubmissionDoc(
        document_name="가짜 서류", source_chunk_id="c1", evidence_quote="관계자는 서류를 제출해야만 합니다."
    )]), [chunk], {"a.pdf"})
    assert result.documents[0].verification_status == "failed"
    assert result.documents[0].evidence_match == "failed"


def test_contact_excerpt_keeps_the_phone_number():
    from src.evidence_validator import validate
    from src.schemas import Chunk, Contact, ExtractionResult, Source
    text = "문의: 구매 담당자 051-664-3016으로 연락하시기 바랍니다."
    chunk = Chunk(chunk_id="c1", text=text, source=Source(filename="a.pdf", file_type="pdf", page=1))
    result = validate(ExtractionResult(contacts=[Contact(
        name="담당자", phone="051-664-3016", source_chunk_id="c1",
        evidence_quote="문의: 구매 담당자 051-664-3016으로 연락하시기 바랍니다."
    )]), [chunk], {"a.pdf"})
    item = result.contacts[0]
    assert item.verification_status == "verified" and "051-664-3016" in item.evidence_quote


def test_conditional_cues_override_required_and_submitter_follows_stage():
    from src.postprocess import normalize_result
    from src.schemas import Chunk, ExtractionResult, Qualification, Source, SubmissionDoc
    chunk = Chunk(chunk_id="c1", text=(
        "가. 미등록 업체는 전자입찰시스템에 사용자 등록을 하여야 합니다. "
        "나. 필요한 경우 보증서를 제출하여야 합니다. "
        "다. 계약상대자는 거래명세서를 발급하여야 합니다. "
        "라. 요청하는 경우 낙찰대상자는 증빙서류를 제출하여야 합니다."
    ), source=Source(filename="notice.pdf", file_type="pdf", page=2))
    result = ExtractionResult(
        qualifications=[Qualification(item="사용자 등록", requirement_status="required", source_chunk_id="c1",
                                       evidence_quote="미등록 업체는 전자입찰시스템에 사용자 등록을 하여야 합니다.")],
        documents=[
            SubmissionDoc(document_name="보증서", requirement_status="required", submission_stage="contract_execution",
                          submitted_by="bidder", source_chunk_id="c1", evidence_quote="필요한 경우 보증서를 제출하여야 합니다."),
            SubmissionDoc(document_name="거래명세서", requirement_status="required", submission_stage="contract_execution",
                          submitted_by="bidder", source_chunk_id="c1", evidence_quote="계약상대자는 거래명세서를 발급하여야 합니다."),
            SubmissionDoc(document_name="증빙서류", requirement_status="required", submission_stage="awardee_only",
                          submitted_by="bidder", source_chunk_id="c1", evidence_quote="요청하는 경우 낙찰대상자는 증빙서류를 제출하여야 합니다."),
        ],
    )
    normalized = normalize_result(result, [chunk])
    assert normalized.qualifications[0].requirement_status == "conditional"
    assert normalized.documents[0].requirement_status == "conditional"
    assert normalized.documents[0].submitted_by == "unclear"
    assert normalized.documents[1].submitted_by == "contractor"
    assert normalized.documents[2].requirement_status == "conditional"
    assert normalized.documents[2].submitted_by == "awardee"


def test_unconditional_required_items_remain_required():
    from src.postprocess import normalize_result
    from src.schemas import Chunk, ExtractionResult, Source, SubmissionDoc
    chunk = Chunk(chunk_id="c1", text="모든 입찰자는 사업자등록증 사본을 제출하여야 합니다.",
                  source=Source(filename="notice.pdf", file_type="pdf", page=2))
    result = ExtractionResult(documents=[SubmissionDoc(
        document_name="사업자등록증 사본", requirement_status="required", submission_stage="bid_submission",
        submitted_by="unclear", source_chunk_id="c1", evidence_quote=chunk.text
    )])
    normalized = normalize_result(result, [chunk])
    assert normalized.documents[0].requirement_status == "required"
    assert normalized.documents[0].submitted_by == "bidder"


def test_candidate_recall_includes_alternative_quotes_and_mentions():
    from src.evaluator import evaluate
    from src.schemas import Chunk, ExtractionResult, Source
    gold = {
        "status": "reviewed",
        "participation_requirements": [{
            "id": "Q1", "label": "등록 정보", "quote": "대표자 정보가 정확해야 합니다",
            "alt_quotes": ["사업자 등록 내용을 확인해야 합니다"],
            "mentions": [{"quote": "주소와 상호가 등록 정보와 일치해야 합니다"}],
        }],
        "submission_documents": [], "contract_documents": [], "other_conditions": [],
    }
    candidates = [Chunk(chunk_id="c1", text="사업자 등록 내용을 확인해야 합니다",
                        source=Source(filename="notice.pdf", file_type="pdf", page=2))]
    metrics = evaluate(gold, ExtractionResult(), candidates)
    assert metrics.candidate_recall == 1.0
