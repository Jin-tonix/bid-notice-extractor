# 전체 파이프라인: 수집 -> 파싱 -> 필터(A/B/C/H) -> Qwen 추출 -> 근거 검증
import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import threading
import time
from urllib.parse import urlparse
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

from src.chunker import MAX_CHARS, _split_long, parse_file
from src.ocr import OcrBudget
from src.downloader import DownloadResult, download_all
from src.evidence_validator import validate
from src.postprocess import normalize_result
from src.collector.collect import collect_notice
from src.collector.models import Issue, NoticePage
from src.decision_filter import DecisionError, DecisionScores, score_decisions, select_decisions
from src.llm_extractor import SYSTEM_PROMPT, LLMStats, _schema, extract, keep_contacts
from src.retrieval import DEFAULT_QUERY, select_hybrid
from src.schemas import Chunk, ExtractionResult, Source
from src.ziputil import extract_zip

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("BIDLENS_DATA_DIR", ROOT / "data"))  # 서버리스에서는 /tmp 로 바꾼다
CACHE = DATA / "results" / "cache"
_PARSED: dict[str, tuple[list[Chunk], list[str], list[Issue]]] = {}
STEPS = ["fetch", "download", "parse", "filter", "extract", "validate"]


class CollectionError(RuntimeError):
    """수집 단계에서 더 진행할 수 없을 때. 사용자에게 보여 줄 issues 를 담는다."""

    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(f"{i.kind}: {i.message}" for i in issues) or "collection failed")


class PipelineResult(BaseModel):
    notice: NoticePage
    variant: str
    n_chunks: int
    candidates: list[Chunk]
    result: ExtractionResult
    llm: LLMStats
    decision_calls: int = 0
    filter_model: str = ""
    issues: list[Issue] = Field(default_factory=list)
    adapter: str = ""
    filter_tokens: int = 0
    filter_cost_usd: float = 0.0
    decision_scores: dict[str, float] = Field(default_factory=dict)
    timings: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)


def _safe(on_event: Callable[[dict], None] | None, event: dict) -> None:
    """진행 이벤트를 보낸다. 받는 쪽이 실패해도 분석에는 영향이 없다."""
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:  # noqa: BLE001
        log.debug("progress listener failed", exc_info=True)


def collect_chunks(page: NoticePage, raw: Path, warnings: list[str],
                   results: list[DownloadResult] | None = None,
                   issues: list[Issue] | None = None,
                   on_event: Callable[[dict], None] | None = None) -> tuple[list[Chunk], list[str]]:
    issues = issues if issues is not None else []
    results = results if results is not None else download_all(page.attachments, raw)
    chunks: list[Chunk] = []
    names: list[str] = []
    jobs: list[tuple[Path, int, str | None]] = []
    idx = 0
    for r in results:
        if r.path is None:
            warnings.append(f"download failed: {r.name} ({r.error})")
            issues.append(Issue(stage="download", kind=r.kind or "download_failed", subject=r.name, message=r.error or ""))
            continue
        members: list[tuple[Path, str | None]] = [(r.path, None)]
        if r.path.suffix.lower() == ".zip":
            try:
                out = extract_zip(r.path, raw.parent / "extracted" / r.path.stem)
                members = [(p, r.path.name) for p in out if p.suffix.lower() != ".zip"]
            except (ValueError, OSError) as e:
                warnings.append(f"zip failed: {r.name} ({e})")
                issues.append(Issue(stage="parse", kind="zip_failed", subject=r.name, message=str(e)[:120]))
                continue
        for path, archive in members:
            idx += 1
            jobs.append((path, idx, archive))
    # 이미지 인식 모델(OCR_BACKEND=gateway)로 읽을 때만 파일을 동시에 읽고 OCR 호출 수·시간 상한을 둔다.
    # PaddleOCR 엔진은 한 번에 하나만 쓰므로 동작이 달라지지 않는다.
    gateway = os.environ.get("OCR_BACKEND") == "gateway"
    try:
        workers = int(os.environ.get("PARSE_PARALLEL", "4")) if gateway else 1
    except ValueError:
        workers = 4 if gateway else 1
    workers = max(1, min(workers, len(jobs) or 1))
    budget = None
    if gateway:
        try:
            calls, secs = int(os.environ.get("OCR_MAX_CALLS", "24")), float(os.environ.get("OCR_BUDGET_S", "45"))
        except ValueError:
            calls, secs = 24, 45.0
        budget = OcrBudget(calls, time.time() + secs, on_use=(lambda n: _safe(on_event, {"event": "progress", "stage": "parse", "what": "ocr_calls", "done": n})) if on_event else None)
    kw = {"budget": budget} if budget is not None else {}
    total_files, finished, count_lock = len(jobs), [0], threading.Lock()
    if on_event:  # 시작할 때 전체 파일 수를 알린다(실제로 센 값)
        _safe(on_event, {"event": "progress", "stage": "parse", "what": "files", "done": 0, "total": total_files})

    def parse_one(j: tuple[Path, int, str | None]) -> tuple[list[Chunk], Issue | None]:
        out = parse_file(j[0], j[1], j[2], **kw)
        if on_event:
            with count_lock:  # 번호를 올린 순서대로 알린다(알림은 큐에 넣기만 하므로 오래 잡지 않는다)
                finished[0] += 1
                _safe(on_event, {"event": "progress", "stage": "parse", "what": "files", "done": finished[0], "total": total_files})
        return out

    with ThreadPoolExecutor(max_workers=workers) as pool:
        parsed = list(pool.map(parse_one, jobs))  # 결과는 파일 순서대로 돌려받는다
    for (path, _, _), (got, issue) in zip(jobs, parsed):
        if issue:
            warnings.append(f"{issue.kind}: {path.name}")
            issues.append(issue)
        chunks += got
        names.append(path.name)
    return chunks, names


def page_chunks(page: NoticePage, url: str) -> list[Chunk]:
    """공고 본문 텍스트를 chunk 로 만든다. 첨부 문서에서 읽은 내용이 없을 때(본문이 곧 공고인 페이지)에만 쓴다."""
    text = (page.body_text or "").strip()
    if len(text) < 200:
        return []
    host = urlparse(url).netloc or "page"
    pieces = [p.strip() for p in _split_long(text) if p.strip()]
    return [Chunk(chunk_id=f"page_{i:03d}", text=p,
                  source=Source(filename=f"{host} (공고 페이지)", file_type="html", section=page.title[:60] or None))
            for i, p in enumerate(pieces, start=1) if len(p) <= MAX_CHARS * 1.3]


def _cache_path(model: str, chunk: Chunk, title: str) -> Path:
    key = json.dumps([model, SYSTEM_PROMPT, _schema(), title, chunk.chunk_id, chunk.text], sort_keys=True)
    h = hashlib.sha256(key.encode()).hexdigest()[:20]
    return CACHE / hashlib.sha256(model.encode()).hexdigest()[:8] / f"{chunk.chunk_id}_{h}.json"


def extract_per_chunk(chunks: list[Chunk], title: str, deadline: float | None = None) -> tuple[ExtractionResult, LLMStats]:
    """청크마다 한 번씩 추출하고 결과를 디스크에 캐시한다(temperature 0이라 같은 입력은 같은 출력)."""
    model = os.environ.get("LLM_MODEL", "qwen3:1.7b")
    merged, total = ExtractionResult(), LLMStats()
    seen: set[tuple[str, str]] = set()
    for i, c in enumerate(chunks):
        if deadline is not None and time.time() > deadline:
            total.skipped_chunks = len(chunks) - i  # 시간 상한: 남은 chunk 는 처리하지 않고 알린다
            break
        p = _cache_path(model, c, title)
        res = st = None
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                res, st = ExtractionResult.model_validate(d["result"]), LLMStats.model_validate(d["stats"])
            except (ValueError, KeyError):
                res = st = None  # 깨진 캐시는 없는 것으로 본다
        if res is not None:
            total.cache_hits += 1
        if res is None or st is None:
            res, st = extract([c], title, batch_chars=10**9)
            for item in [*res.qualifications, *res.documents, *res.other_conditions, *res.contacts]:
                item.source_chunk_id = c.chunk_id  # 청크 단위 호출이라 출처는 모델이 아니라 우리가 정한다
            if not st.errors:  # 실패한 호출은 캐시하지 않는다
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps({"result": res.model_dump(), "stats": st.model_dump()},
                                          ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, p)
        total.calls += st.calls
        total.prompt_tokens += st.prompt_tokens
        total.completion_tokens += st.completion_tokens
        total.seconds += st.seconds
        total.errors += st.errors
        res.contacts = keep_contacts(res.contacts)
        for kind in ("qualifications", "documents", "other_conditions", "contacts"):
            for item in getattr(res, kind):
                key = (kind, re.sub(r"\s+", "", item.evidence_quote))
                if key not in seen:
                    seen.add(key)
                    getattr(merged, kind).append(item)
    return merged, total


def run_pipeline(url: str, variant: str = "A", on_step: Callable[[str], None] = lambda s: None,
                 k: int = 12, threshold: float | None = None,
                 decision_scores: DecisionScores | None = None, reuse_parse: bool = False,
                 max_llm_chunks: int | None = None, time_budget_s: float | None = None,
                 llm_batch: bool = False, strict: bool | None = None, data_dir: Path | None = None,
                 max_score_chunks: int | None = None,
                 on_event: Callable[[dict], None] | None = None) -> PipelineResult:
    if variant not in ("A", "B", "C", "H"):
        raise ValueError(f"unknown variant: {variant}")
    t_start = time.time()
    net_deadline = (t_start + time_budget_s) if time_budget_s else None  # 수집·다운로드까지 같은 전체 시간 상한을 쓴다
    data = data_dir if data_dir is not None else DATA
    timings: dict[str, float] = {}
    warnings: list[str] = []

    def begin(name: str) -> None:
        _safe(on_event, {"event": "stage", "name": name, "state": "start"})

    def tick(name: str, t0: float) -> None:
        timings[name] = round(time.time() - t0, 2)
        on_step(name)
        _safe(on_event, {"event": "stage", "name": name, "state": "done", "seconds": timings[name]})

    ev = {"on_event": (lambda e: _safe(on_event, e))} if on_event else {}  # 듣는 쪽이 없으면 도우미는 예전과 똑같이 호출한다

    begin("fetch")
    t0 = time.time()
    collected = collect_notice(url, strict=strict, deadline=net_deadline)
    issues: list[Issue] = list(collected.issues)
    if collected.page is None:
        raise CollectionError(issues)
    page = collected.page
    tick("fetch", t0)
    begin("download")
    t0 = time.time()
    results = download_all(page.attachments, data / "raw", strict=strict, deadline=net_deadline, **ev)
    tick("download", t0)
    begin("parse")
    t0 = time.time()
    if reuse_parse and url in _PARSED:  # 실험에서 같은 공고를 여러 번 돌릴 때 파싱을 반복하지 않는다
        chunks, names, parse_issues = _PARSED[url]
    else:
        parse_issues = []
        chunks, names = collect_chunks(page, data / "raw", warnings, results, parse_issues, **ev)
        if reuse_parse:
            _PARSED[url] = (chunks, names, parse_issues)
    issues += parse_issues
    if not chunks:  # 첨부에서 읽은 내용이 없으면 공고 본문 자체를 분석한다
        chunks = page_chunks(page, url)
        names = names + sorted({c.source.filename for c in chunks})
        if chunks:
            issues.append(Issue(stage="parse", kind="page_body_used", subject=url,
                                message="첨부에서 읽은 내용이 없어 공고 페이지 본문을 분석했습니다"))
    if max_score_chunks is not None and len(chunks) > max_score_chunks:  # 점수 계산 전에 상한을 둔다(판단 모델 호출 수 제한)
        issues.append(Issue(stage="parse", kind="chunks_truncated", subject="",
                            message=f"chunk {len(chunks)}개 중 앞의 {max_score_chunks}개만 분석했습니다(처리량 상한)"))
        chunks = chunks[:max_score_chunks]
    tick("parse", t0)

    begin("filter")
    t0 = time.time()
    scores: DecisionScores | None = None
    cands = chunks
    if variant in ("B", "H"):
        cands = select_hybrid(chunks, DEFAULT_QUERY, k)
    if variant in ("B", "C"):
        thr = threshold if threshold is not None else float(os.environ.get("DECISION_THRESHOLD", "0.5"))
        ctx = f"{page.title} / {page.agency} / {page.notice_no}"
        try:
            scores = decision_scores or score_decisions(cands, ctx, **ev)
            unscored = [c for c in cands if c.chunk_id in set(scores.missing)]
            cands = [c for c in cands if c in select_decisions(cands, scores.scores, thr) or c in unscored]
            warnings += [f"decision model gave no score for {m}; chunk kept unfiltered" for m in scores.missing]
        except DecisionError as e:
            raise RuntimeError(f"decision model not available, variant {variant} not run: {e}") from e
    tick("filter", t0)

    if max_llm_chunks is not None and len(cands) > max_llm_chunks:
        issues.append(Issue(stage="parse", kind="llm_chunks_truncated", subject="",
                            message=f"추출 대상 {len(cands)}개 중 앞의 {max_llm_chunks}개만 처리했습니다(처리량 상한)"))
        if scores is not None and scores.scores:  # 판단 모델 점수가 있으면 점수 상위 chunk 를 남기고, 문서 순서는 유지한다
            top = sorted(cands, key=lambda c: scores.scores.get(c.chunk_id, 0.0), reverse=True)[:max_llm_chunks]
            keep = {c.chunk_id for c in top}
            cands = [c for c in cands if c.chunk_id in keep]
        else:
            cands = cands[:max_llm_chunks]
    begin("extract")
    t0 = time.time()
    deadline = (t_start + time_budget_s) if time_budget_s else None
    if llm_batch:  # 라이브 분석: chunk 여러 개를 한 번에 보내 호출 수를 줄인다(무료 구간은 분당 요청 수가 적다)
        result, stats = extract(cands, page.title, batch_chars=int(os.environ.get("LLM_BATCH_CHARS", "6000")),
                                deadline=deadline, **ev)
    else:
        result, stats = extract_per_chunk(cands, page.title, deadline)
    if stats.skipped_chunks:
        issues.append(Issue(stage="parse", kind="time_budget_exceeded", subject="",
                            message=f"시간 상한으로 {stats.skipped_chunks}개 chunk 는 처리하지 못했습니다(일부 결과)"))
    if stats.errors:  # 호출이 실패했는데 빈 결과를 조용히 돌려주지 않는다(내용은 비밀이 섞일 수 있어 개수만 알린다)
        issues.append(Issue(stage="parse", kind="llm_failed", subject="",
                            message=f"추출 모델 호출 {len(stats.errors)}번이 실패했습니다. 결과가 비었거나 일부일 수 있습니다."))
    tick("extract", t0)
    begin("validate")
    t0 = time.time()
    result = normalize_result(result, chunks)
    result = validate(result, chunks, set(names))
    tick("validate", t0)
    return PipelineResult(
        notice=page, variant=variant, n_chunks=len(chunks), candidates=cands, result=result, llm=stats,
        decision_calls=scores.calls if scores else 0, filter_model=scores.model if scores else "",
        filter_tokens=scores.input_tokens if scores else 0, filter_cost_usd=scores.cost_usd if scores else 0.0, decision_scores=scores.scores if scores else {},
        timings=timings, warnings=warnings, files=names, issues=issues, adapter=collected.adapter,
    )
