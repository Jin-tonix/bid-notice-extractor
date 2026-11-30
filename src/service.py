# 라이브 분석 서비스: 웹(Vercel 함수)이 호출하는 공통 로직. 기본값은 꺼짐이고, 입력 검증과 처리량·시간 상한을 둔다.
import hmac
import os
import re
import shutil
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from src.collector.models import Issue
from src.schemas import contact_rows
from src.netguard import is_public_url
from src.pipeline import CollectionError, PipelineResult, run_pipeline

DEFAULT_MAX_LLM_CHUNKS = 25
DEFAULT_MAX_SCORE_CHUNKS = 60
DEFAULT_TIME_BUDGET_S = 30


_HITS: dict[str, list[float]] = defaultdict(list)
_LOCK = threading.Lock()
RATE_LIMIT = 5  # IP 하나당 10분에 5번(서버리스라 인스턴스별 최선 노력 제한이다)
RATE_WINDOW_S = 600


def _rate_limited(client: str) -> bool:
    now = time.time()
    with _LOCK:
        hits = [t for t in _HITS[client] if now - t < RATE_WINDOW_S]
        if len(hits) >= RATE_LIMIT:
            _HITS[client] = hits
            return True
        hits.append(now)
        _HITS[client] = hits
        return False


def _clean(msg: str) -> str:
    """오류 메시지에서 서버 경로를 지운다."""
    return re.sub(r"(?:/[\w.\-~]+){2,}", "<path>", msg or "")[:200]


def _issues(items) -> list[dict]:
    out = []
    for i in items:
        d = i.model_dump()
        d["message"] = _clean(d.get("message", ""))
        out.append(d)
    return out


def _fail(error: str, message: str, issues: list[Issue] | None = None) -> dict:
    return {"ok": False, "error": error, "message": message, "issues": _issues(issues or [])}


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
        "contacts": contact_rows(res.contacts, lambda cid: _location(r, cid)),
        "issues": _issues(r.issues),
        "files": r.files,
        "counts": {"chunks_total": r.n_chunks, "chunks_to_llm": len(r.candidates), "llm_calls": r.llm.calls,
                   "prompt_tokens": r.llm.prompt_tokens, "completion_tokens": r.llm.completion_tokens},
        "timings": r.timings, "seconds": round(seconds, 1),
        "models": {"llm": os.environ.get("LLM_MODEL", ""), "filter": r.filter_model},
    }


def precheck(payload: dict, client: str = "") -> dict | None:
    """분석을 시작하기 전의 검사(사용 가능, 접근 코드, 요청 횟수 제한, 주소). 걸리면 오류 본문을, 통과하면 None 을 돌려준다.
    스트리밍 응답을 열기 전에 이것만 먼저 해서, 오류가 정상적인 HTTP 상태로 나가게 한다(요청 횟수는 한 번만 센다)."""
    if os.environ.get("ANALYZE_ENABLED") != "1":
        return _fail("disabled", "이 배포에서는 라이브 분석이 꺼져 있습니다. 저장된 결과를 보거나 로컬 앱에서 실행하세요.")
    code = os.environ.get("DEMO_CODE")
    if not code and os.environ.get("ANALYZE_PUBLIC") != "1":  # 접근 코드도 없고 공개 허용도 없으면 닫아 둔다
        return _fail("disabled", "접근 코드(DEMO_CODE)가 설정되지 않아 라이브 분석이 꺼져 있습니다.")
    given = (payload or {}).get("code")
    if code and not (isinstance(given, str) and hmac.compare_digest(given.encode(), code.encode())):
        return _fail("access_code_required", "접근 코드가 필요합니다.")
    if client and _rate_limited(client):
        return _fail("rate_limited", "요청이 너무 많습니다. 잠시 후 다시 시도하세요.")
    url = (payload or {}).get("url")
    if not isinstance(url, str) or len(url) > 2000 or not is_public_url(url, strict=True):
        return _fail("invalid_url", "공개된 http(s) 공고 주소를 입력해 주세요(내부망·로컬 주소는 사용할 수 없습니다).")
    return None


def run(payload: dict, client: str = "", on_event: Callable[[dict], None] | None = None) -> dict:
    """사전 검사를 통과한 요청을 실제로 분석한다."""
    url = payload["url"]
    t0 = time.time()
    work = Path(tempfile.mkdtemp(prefix="bidlens_"))  # 요청마다 따로 쓰고 끝나면 지운다(다른 요청과 섞이지 않는다)
    try:
        r = run_pipeline(url.strip(), "C",
                         llm_batch=True, strict=True, data_dir=work, **({"on_event": on_event} if on_event else {}),
                         max_llm_chunks=int(os.environ.get("MAX_LLM_CHUNKS", DEFAULT_MAX_LLM_CHUNKS)),
                         max_score_chunks=int(os.environ.get("MAX_SCORE_CHUNKS", DEFAULT_MAX_SCORE_CHUNKS)),
                         time_budget_s=float(os.environ.get("TIME_BUDGET_S", DEFAULT_TIME_BUDGET_S)))
    except CollectionError as e:
        return _fail("collection_failed", "공고 페이지를 수집하지 못했습니다.", e.issues)
    except Exception:  # noqa: BLE001 - 내부 오류의 세부 내용(키·경로 등)은 밖으로 내보내지 않는다
        return _fail("internal_error", "분석 중 오류가 발생했습니다. 잠시 후 다시 시도하세요.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _public(r, time.time() - t0)


def analyze(payload: dict, client: str = "", on_event: Callable[[dict], None] | None = None) -> dict:
    return precheck(payload, client) or run(payload, client, on_event)
