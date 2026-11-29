# 라이브 분석 서비스(Vercel 함수 뒤의 공통 로직): 안전한 기본값, 입력 검증, 상한, 공개 JSON 형태 (파이프라인은 가짜)
import io
import json
from unittest.mock import patch

import pytest

import src.pipeline as P
from src import service
from src.collector.models import CollectResult, Issue, NoticePage
from src.llm_extractor import LLMStats
from src.ocr import OcrUnavailable
from src.schemas import Chunk, ExtractionResult, Qualification, Source, SubmissionDoc


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """성공 경로 테스트는 DNS 에 의존하지 않는다. 주소 검사 자체는 test_netguard 와 invalid_url 테스트가 따로 확인한다."""
    real = service.is_public_url
    monkeypatch.setattr(service, "is_public_url", lambda u, **kw: real(u, **kw) if _literal_or_bad(u) else True)


@pytest.fixture(autouse=True)
def _public_mode(monkeypatch):
    monkeypatch.setenv("ANALYZE_PUBLIC", "1")


def _literal_or_bad(u) -> bool:
    return (not isinstance(u, str)) or any(x in u for x in ("localhost", "127.", "10.0", "169.254", "[::1]", "ftp:", "javascript:")) \
        or "://" not in u or not u


def _result():
    ch = Chunk(chunk_id="doc_01_page_02_001", text="소기업 확인서를 소지한 업체이어야 합니다.",
               source=Source(filename="공고문.pdf", file_type="pdf", page=2))
    q = Qualification(item="소기업", requirement_status="required", source_chunk_id=ch.chunk_id,
                      evidence_quote="소기업 확인서를 소지한 업체", verification_status="verified")
    d = SubmissionDoc(document_name="확인서", source_chunk_id=ch.chunk_id, evidence_quote="소기업 확인서",
                      submission_stage="bid_submission", verification_status="verified")
    return P.PipelineResult(notice=NoticePage(title="공고", agency="기관", notice_no="N-1"), variant="C", n_chunks=3,
                            candidates=[ch], result=ExtractionResult(qualifications=[q], documents=[d]),
                            llm=LLMStats(calls=1, prompt_tokens=10, completion_tokens=5),
                            timings={"fetch": 0.1, "parse": 1.0}, files=["공고문.pdf"], adapter="generic",
                            issues=[Issue(stage="parse", kind="ocr_unavailable", subject="a.png", message="OCR 사용 불가")])


def test_disabled_by_default_and_never_calls_the_pipeline(monkeypatch):
    monkeypatch.delenv("ANALYZE_ENABLED", raising=False)
    with patch("src.service.run_pipeline") as rp:
        out = service.analyze({"url": "https://x.kr/n/1"})
    assert out["ok"] is False and out["error"] == "disabled" and rp.call_count == 0


def test_requires_access_code_when_configured(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.setenv("DEMO_CODE", "열쇠")
    with patch("src.service.run_pipeline", return_value=_result()) as rp:
        assert service.analyze({"url": "https://x.kr/n/1"})["error"] == "access_code_required"
        assert service.analyze({"url": "https://x.kr/n/1", "code": "틀림"})["error"] == "access_code_required"
        ok = service.analyze({"url": "https://x.kr/n/1", "code": "열쇠"})
    assert ok["ok"] is True and rp.call_count == 1


@pytest.mark.parametrize("url", ["", "ftp://x/y", "javascript:alert(1)", "http://localhost/x", "http://127.0.0.1/x",
                                 "http://10.0.0.5/x", "http://169.254.169.254/latest", "http://[::1]/x", "not a url", None])
def test_invalid_or_internal_urls_are_rejected_before_any_request(monkeypatch, url):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.delenv("DEMO_CODE", raising=False)
    with patch("src.service.run_pipeline") as rp:
        out = service.analyze({"url": url})
    assert out["ok"] is False and out["error"] == "invalid_url" and rp.call_count == 0


def test_success_shape_has_quotes_locations_issues_and_no_internal_fields(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.delenv("DEMO_CODE", raising=False)
    with patch("src.service.run_pipeline", return_value=_result()):
        out = service.analyze({"url": "https://site.kr/n/1?utm_source=x"})
    assert out["ok"] and out["notice"]["title"] == "공고" and out["adapter"] == "generic"
    q = out["qualifications"][0]
    assert q["quote"] and q["verification"] == "verified" and q["location"] == "공고문.pdf p.2"
    assert out["documents"][0]["stage"] == "bid_submission"
    assert out["issues"][0]["kind"] == "ocr_unavailable"
    assert out["counts"]["chunks_total"] == 3 and "cache" not in json.dumps(out) and "ocr_lines" not in json.dumps(out)


def test_collection_failure_is_returned_as_user_readable_issues(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    err = P.CollectionError([Issue(stage="fetch", kind="login_required", subject="u", message="로그인이 필요합니다")])
    with patch("src.service.run_pipeline", side_effect=err):
        out = service.analyze({"url": "https://site.kr/n/1"})
    assert out["ok"] is False and out["error"] == "collection_failed" and out["issues"][0]["kind"] == "login_required"


def test_unexpected_errors_do_not_leak_details(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    with patch("src.service.run_pipeline", side_effect=RuntimeError("secret-key-abc in traceback")):
        out = service.analyze({"url": "https://site.kr/n/1"})
    assert out["ok"] is False and out["error"] == "internal_error" and "secret" not in json.dumps(out)


def test_limits_are_passed_to_the_pipeline(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.setenv("MAX_LLM_CHUNKS", "7")
    monkeypatch.setenv("TIME_BUDGET_S", "33")
    with patch("src.service.run_pipeline", return_value=_result()) as rp:
        service.analyze({"url": "https://site.kr/n/1"})
    assert rp.call_args.kwargs["max_llm_chunks"] == 7 and rp.call_args.kwargs["time_budget_s"] == 33


def test_vercel_handler_returns_json_and_rejects_bad_body(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    from api.analyze import handler

    class Fake(handler):
        def __init__(self, body: bytes):
            self.rfile, self.wfile = io.BytesIO(body), io.BytesIO()
            self.headers = {"Content-Length": str(len(body))}
            self.status = None

        def send_response(self, code, message=None):
            self.status = code

        def send_header(self, *a): ...
        def end_headers(self): ...

    h = Fake(b"not json")
    h.do_POST()
    assert h.status == 400 and json.loads(h.wfile.getvalue())["error"] == "bad_request"
    with patch("src.service.run_pipeline", return_value=_result()):
        h2 = Fake(json.dumps({"url": "https://site.kr/n/1"}).encode())
        h2.do_POST()
    assert h2.status == 200 and json.loads(h2.wfile.getvalue())["ok"] is True


def test_without_access_code_or_public_flag_the_service_stays_closed(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.delenv("DEMO_CODE", raising=False)
    monkeypatch.delenv("ANALYZE_PUBLIC", raising=False)
    assert service.analyze({"url": "https://example.org/n"})["error"] == "disabled"


def test_access_code_compare_is_exact(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.setenv("DEMO_CODE", "열쇠")
    assert service.analyze({"url": "https://example.org/n", "code": ["열쇠"]})["error"] == "access_code_required"
    assert service.analyze({"url": "https://example.org/n", "code": "열쇠 "})["error"] == "access_code_required"


def test_per_client_rate_limit(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    service._HITS.clear()
    out = [service.analyze({"url": "ftp://x"}, client="1.2.3.4")["error"] for _ in range(service.RATE_LIMIT + 1)]
    assert out[:-1] == ["invalid_url"] * service.RATE_LIMIT and out[-1] == "rate_limited"


def test_server_paths_are_removed_from_issue_messages():
    assert "/var/folders" not in service._clean("zip failed /var/folders/ab/cd/x.zip bad")


def test_pipeline_gets_strict_mode_and_a_private_temp_dir(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    seen = {}

    def fake(url, variant, **kw):
        seen.update(kw)
        return _result()
    with patch.object(service, "run_pipeline", fake):
        service.analyze({"url": "https://example.org/n"})
    assert seen["strict"] is True and seen["data_dir"].name.startswith("bidlens_") and not seen["data_dir"].exists()
    assert seen["max_score_chunks"] > 0
