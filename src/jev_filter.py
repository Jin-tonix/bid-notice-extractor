# Jev(TypeSafe) Noul 점수로 관련 청크를 거른다. 점수가 없으면 점수를 만들지 않는다.
import os

import requests
from pydantic import BaseModel, Field

from src.schemas import Chunk

QUESTION = ("Does this chunk contain an explicit participation qualification or a required "
            "submission document for this tender?")
MODEL = "typesafe-ai/jev"


class JevError(RuntimeError):
    pass


class JevScores(BaseModel):
    scores: dict[str, float] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    calls: int = 0


def score_jev(chunks: list[Chunk], notice_context: str, batch: int | None = None,
              base: str | None = None, key: str | None = None, timeout: int = 60) -> JevScores:
    base = (base or os.environ.get("JEV_BASE_URL", "")).rstrip("/")
    key = key or os.environ.get("JEV_API_KEY", "")
    batch = batch or int(os.environ.get("JEV_BATCH", "25"))
    if not base or not key:
        raise JevError("JEV_BASE_URL / JEV_API_KEY not set")
    out = JevScores()
    for i in range(0, len(chunks), batch):
        part = chunks[i:i + batch]
        questions = {c.chunk_id: {"type": "noul", "instructions": f"{QUESTION}\n\nChunk:\n{c.text}"}
                     for c in part}
        try:
            r = requests.post(f"{base}/v1/systemone",
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                              json={"state": {"tender": notice_context}, "model": MODEL, "questions": questions},
                              timeout=timeout)
        except requests.RequestException as e:
            raise JevError(f"request failed: {type(e).__name__}") from e
        out.calls += 1
        if r.status_code != 200:
            raise JevError(f"HTTP {r.status_code}: {r.text[:160]}")
        try:
            answers = r.json().get("answers", {})
        except (ValueError, AttributeError) as e:
            raise JevError("response is not valid JSON") from e
        if not isinstance(answers, dict):
            answers = {}
        for c in part:
            entry = answers.get(c.chunk_id)
            noul = entry.get("noul") if isinstance(entry, dict) else None
            if isinstance(noul, (int, float)) and not isinstance(noul, bool) and noul == noul:
                out.scores[c.chunk_id] = float(noul)
            else:
                out.missing.append(c.chunk_id)
    return out


def select_jev(chunks: list[Chunk], scores: dict[str, float], threshold: float) -> list[Chunk]:
    """임계값 이상인 청크를 전부 유지한다(Top-N 없음). 점수 없는 청크는 제외한다."""
    return [c for c in chunks if scores.get(c.chunk_id, -1.0) >= threshold]
