# 판단 모델(Jev 또는 같은 방식의 무료 판단 모델)의 predicate(Noul) 확률로 관련 청크를 거른다.
# Vercel AI Gateway 통합 Decisions API: POST {base}/decisions. 점수가 없으면 점수를 만들지 않는다.
import os
import time
from collections.abc import Callable

import requests
from pydantic import BaseModel, Field

from src.schemas import Chunk

QUESTION = ("Does this chunk contain an explicit participation qualification or a required "
            "submission document for this tender?")
DEFAULT_BASE = "https://ai-gateway.vercel.sh/v1"
DEFAULT_MODEL = "perplexity/pplx-decider-flash-v1.3"  # 무료 구간 판단 모델 13개 비교에서 재현율 1.0, 가장 적게 남김(filter_model_bench.json)
MAX_INSTRUCTIONS = 2000
MAX_RETRIES = 3


class JevError(RuntimeError):
    pass


class JevScores(BaseModel):
    scores: dict[str, float] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    calls: int = 0
    model: str = ""
    input_tokens: int = 0
    cost_usd: float = 0.0


def _prob(answer: object) -> float | None:
    if not isinstance(answer, dict) or answer.get("type") != "predicate":
        return None
    p = answer.get("probability")
    if isinstance(p, bool) or not isinstance(p, (int, float)) or p != p or not 0 <= p <= 1:
        return None
    return float(p)


def score_jev(chunks: list[Chunk], notice_context: str, batch: int | None = None,
              base: str | None = None, key: str | None = None, model: str | None = None,
              timeout: int | None = None, on_event: Callable[[dict], None] | None = None) -> JevScores:
    base = (base or os.environ.get("DECISION_BASE_URL", DEFAULT_BASE)).rstrip("/")
    key = key or os.environ.get("AI_GATEWAY_API_KEY") or os.environ.get("JEV_API_KEY", "")
    model = model or os.environ.get("DECISION_MODEL", DEFAULT_MODEL)
    batch = batch or int(os.environ.get("JEV_BATCH", "20"))
    timeout = timeout or int(os.environ.get("DECISION_TIMEOUT", "90"))
    if not key:
        raise JevError("AI_GATEWAY_API_KEY / JEV_API_KEY not set")
    out = JevScores(model=model)
    total_batches = -(-len(chunks) // batch)
    for i in range(0, len(chunks), batch):
        part = chunks[i:i + batch]
        questions = [{"type": "predicate", "name": c.chunk_id,
                      "instructions": f"{QUESTION}\n\nChunk:\n{c.text}"[:MAX_INSTRUCTIONS]} for c in part]
        for attempt in range(MAX_RETRIES + 1):
            try:
                r = requests.post(f"{base}/decisions",
                                  headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                  json={"model": model, "input": notice_context, "questions": questions},
                                  timeout=timeout)
            except requests.RequestException as e:
                raise JevError(f"request failed: {type(e).__name__}") from e
            out.calls += 1
            if r.status_code in (401, 402, 403) or r.status_code != 429 or attempt == MAX_RETRIES:
                break
            try:  # 무료 구간은 분당 요청 수가 제한된다. 서버가 알려 준 시간만큼(없으면 15초씩 늘려) 기다렸다가 다시 보낸다
                wait = float((r.headers or {}).get("retry-after", 0))
            except (TypeError, ValueError):
                wait = 0.0
            wait = wait if 0 <= wait <= 60 else 60.0
            time.sleep(max(wait, 15.0 * (attempt + 1)))
        if r.status_code != 200:
            raise JevError(f"HTTP {r.status_code}: {r.text[:160]}")
        try:
            answers = r.json().get("answers", [])
        except (ValueError, AttributeError) as e:
            raise JevError("response is not valid JSON") from e
        if not isinstance(answers, list):
            answers = []
        body = r.json()
        try:
            out.input_tokens += int((body.get("usage") or {}).get("input_tokens", 0))
            out.cost_usd += float((body.get("provider_metadata") or {}).get("gateway", {}).get("cost", 0) or 0)
        except (TypeError, ValueError):
            pass
        for n, c in enumerate(part):
            a = answers[n] if n < len(answers) else None
            p = _prob(a) if isinstance(a, dict) and a.get("name") == c.chunk_id else None
            if p is None:
                out.missing.append(c.chunk_id)
            else:
                out.scores[c.chunk_id] = p
        if on_event:  # 판단 모델 호출 묶음 하나가 실제로 끝났을 때만 알린다
            try:
                on_event({"event": "progress", "stage": "filter", "what": "calls", "done": i // batch + 1, "total": total_batches})
            except Exception:  # noqa: BLE001 - 진행 표시가 판단 모델 호출을 막지 않는다
                pass
    return out


def select_jev(chunks: list[Chunk], scores: dict[str, float], threshold: float) -> list[Chunk]:
    """임계값 이상인 청크를 전부 유지한다(Top-N 없음). 점수 없는 청크는 여기서 제외한다."""
    return [c for c in chunks if scores.get(c.chunk_id, -1.0) >= threshold]
