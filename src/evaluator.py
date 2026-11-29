# 평가: 정답셋과 예측을 1:1로 맞춰 Precision/Recall/F1, 후보 재현율, 근거 정확도를 계산한다
import re
from difflib import SequenceMatcher

from pydantic import BaseModel

from src.schemas import Chunk, ExtractionResult


class Metrics(BaseModel):
    tp: int
    fp: int
    fn: int
    n_gold: int
    n_pred: int
    precision: float
    recall: float
    f1: float
    candidate_recall: float
    evidence_accuracy: float


def _n(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _overlap(a: str, b: str) -> int:
    """정규화한 두 인용문이 겹치는 가장 긴 연속 글자 수. 한쪽 포함이면 짧은 쪽 길이."""
    a, b = _n(a), _n(b)
    if not a or not b:
        return 0
    if a in b or b in a:
        return min(len(a), len(b))
    return SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b)).size


def _matches(pred: str, gold: str) -> bool:
    short = min(len(_n(pred)), len(_n(gold)))
    return short > 0 and _overlap(pred, gold) >= max(min(6, short), int(short * 0.6))


def evaluate(gold: dict, result: ExtractionResult, candidates: list[Chunk],
             allow_draft: bool = False) -> Metrics:
    if gold.get("status") != "reviewed" and not allow_draft:
        raise ValueError("gold set is not human-reviewed; refusing to report accuracy")
    golds = [("q", g) for g in gold["qualifications"]] + [("d", g) for g in gold["documents"]]
    preds = [("q", q.evidence_quote, q.verification_status) for q in result.qualifications] + \
            [("d", d.evidence_quote, d.verification_status) for d in result.documents]
    pairs = sorted(
        ((_overlap(p[1], g[1]["quote"]), i, j)
         for i, p in enumerate(preds) for j, g in enumerate(golds)
         if p[0] == g[0] and p[2] == "verified" and _matches(p[1], g[1]["quote"])),
        reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    for _, i, j in pairs:
        if i not in used_p and j not in used_g:
            used_p.add(i)
            used_g.add(j)
    ignored = {i for i, p in enumerate(preds) if i not in used_p and
               any(_matches(p[1], u["quote"]) for u in gold.get("uncertain", []))}
    tp = len(used_g)
    n_pred = len(preds) - len(ignored)
    fp = n_pred - tp
    fn = len(golds) - tp
    precision = tp / n_pred if n_pred else 0.0
    recall = tp / len(golds) if golds else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    cand_text = _n(" ".join(c.text for c in candidates))
    cand_hit = sum(1 for _, g in golds if _n(g["quote"]) in cand_text)
    verified = sum(1 for p in preds if p[2] == "verified")
    return Metrics(
        tp=tp, fp=fp, fn=fn, n_gold=len(golds), n_pred=n_pred,
        precision=precision, recall=recall, f1=f1,
        candidate_recall=cand_hit / len(golds) if golds else 0.0,
        evidence_accuracy=verified / len(preds) if preds else 0.0,
    )
