# 라이브 분석 서비스: 웹(Vercel 함수)이 호출하는 공통 로직. 기본값은 꺼짐이고, 입력 검증과 처리량·시간 상한을 둔다.
import os
import time

from src.collector.models import Issue
from src.netguard import is_public_url
from src.pipeline import CollectionError, PipelineResult, run_pipeline

DEFAULT_MAX_LLM_CHUNKS = 25
DEFAULT_TIME_BUDGET_S = 30


def _fail(error: str, message: str, issues: list[Issue] | None = None) -> dict:
    return {"ok": False, "error": error, "message": message, "issues": [i.model_dump() for i in issues or []]}


def _location(r: PipelineResult, chunk_id: str) -> str:
    c = next((x for x in r.candidates if x.chunk_id == chunk_id), None)
    if c is None:
        return ""
    s = c.source
    pos = f"p.{s.page}" if s.page else (f"{s.sheet} {s.cell_range}" if s.sheet else (s.image_path or s.file_type))
    return f"{s.archive + ' > ' if s.archive else ''}{s.filename} {pos}".strip()


def _public(r: PipelineResult, seconds: float) -> dict:
    res = r.result
    n = r.notice
    return {
        "ok": True, "adapter": r.adapter, "variant": r.variant,
        "notice": {"title": n.title, "agency": n.agency, "notice_no": n.notice_no, "posted": n.posted,
                   "deadline": n.deadline, "attachments": len(n.attachments)},
        "qualifications": [{"item": q.item, "status": q.requirement_status, "verification": q.verification_status,
                            "quote": q.evidence_quote, "location": _location(r, q.source_chunk_id)}
                           for q in res.qualifications],
        "documents": [{"name": d.document_name, "status": d.requirement_status, "stage": d.submission_stage,
                       "submitted_by": d.submitted_by, "method": d.submission_method, "verification": d.verification_status,
                       "quote": d.evidence_quote, "location": _location(r, d.source_chunk_id)} for d in res.documents],
        "other_conditions": [{"condition": c.condition, "category": c.category, "verification": c.verification_status,
                              "quote": c.evidence_quote, "location": _location(r, c.source_chunk_id)}
                             for c in res.other_conditions],
        "issues": [i.model_dump() for i in r.issues],
        "files": r.files,
        "counts": {"chunks_total": r.n_chunks, "chunks_to_llm": len(r.candidates), "llm_calls": r.llm.calls,
                   "prompt_tokens": r.llm.prompt_tokens, "completion_tokens": r.llm.completion_tokens},
        "timings": r.timings, "seconds": round(seconds, 1),
        "models": {"llm": os.environ.get("LLM_MODEL", ""), "filter": r.filter_model},
    }


def analyze(payload: dict) -> dict:
    if os.environ.get("ANALYZE_ENABLED") != "1":
        return _fail("disabled", "이 배포에서는 라이브 분석이 꺼져 있습니다. 저장된 결과를 보거나 로컬 앱에서 실행하세요.")
    code = os.environ.get("DEMO_CODE")
    if code and (payload or {}).get("code") != code:
        return _fail("access_code_required", "접근 코드가 필요합니다.")
    url = (payload or {}).get("url")
    if not isinstance(url, str) or len(url) > 2000 or not is_public_url(url):
        return _fail("invalid_url", "공개된 http(s) 공고 주소를 입력해 주세요(내부망·로컬 주소는 사용할 수 없습니다).")
    t0 = time.time()
    try:
        r = run_pipeline(url.strip(), "C",
                         llm_batch=True,
                         max_llm_chunks=int(os.environ.get("MAX_LLM_CHUNKS", DEFAULT_MAX_LLM_CHUNKS)),
                         time_budget_s=float(os.environ.get("TIME_BUDGET_S", DEFAULT_TIME_BUDGET_S)))
    except CollectionError as e:
        return _fail("collection_failed", "공고 페이지를 수집하지 못했습니다.", e.issues)
    except Exception:  # noqa: BLE001 - 내부 오류의 세부 내용(키·경로 등)은 밖으로 내보내지 않는다
        return _fail("internal_error", "분석 중 오류가 발생했습니다. 잠시 후 다시 시도하세요.")
    return _public(r, time.time() - t0)
