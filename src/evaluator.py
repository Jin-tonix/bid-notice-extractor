# 평가: 정답셋과 예측을 1:1로 맞춰 Precision/Recall/F1, 후보 재현율, 근거 정확도를 계산한다
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import BaseModel

from src.schemas import Chunk, ExtractionResult, contact_keys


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
    stage_accuracy: float | None = None  # 짝지어진 서류 중 제출 시점 구분이 정답과 같은 비율
    status_accuracy: float | None = None  # 짝지어진 항목 중 필수/조건부 구분이 정답과 같은 비율
    # 문의처는 자격·서류와 성격이 달라 F1에 섞지 않고 따로 센다. 정답셋에 contacts 가 없으면 모두 None.
    contact_tp: int | None = None
    contact_n_gold: int | None = None
    contact_n_pred: int | None = None
    contact_precision: float | None = None
    contact_recall: float | None = None


GOLD_DIR = Path(__file__).resolve().parent.parent / "data" / "gold"


def _same_notice(notice_no: str, gold_no: str) -> bool:
    return bool(gold_no) and (notice_no == gold_no or notice_no.startswith(gold_no + "-"))


def find_gold(notice_no: str, gold_dir: Path = GOLD_DIR) -> Path | None:
    """공고번호에 맞는 정답셋 파일을 찾는다. 없으면 None(그 공고는 정확도를 내지 않는다). 정답셋은 공고마다 따로 둔다."""
    for f in sorted(gold_dir.glob("*.json")):
        try:
            if _same_notice(notice_no, json.loads(f.read_text(encoding="utf-8")).get("notice_no", "")):
                return f
        except (ValueError, OSError):
            continue
    return None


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
    return short > 0 and _overlap(pred, gold) >= max(min(8, short), int(short * 0.6))


def _best(pred: str, gold_item: dict) -> int:
    """정답 항목의 대표 인용문과 보조 인용문(alt_quotes) 중 가장 크게 겹치는 글자 수. 겹치지 않으면 0."""
    quotes = [gold_item["quote"], *gold_item.get("alt_quotes", [])]
    return max((_overlap(pred, q) for q in quotes if _matches(pred, q)), default=0)


def gold_items(gold: dict) -> tuple[list[dict], list[dict]]:
    """(참여자격 항목, 서류 항목). 새 구조(participation/submission/contract)와 옛 구조(qualifications/documents) 모두 지원."""
    quals = gold.get("participation_requirements", gold.get("qualifications", []))
    docs = gold.get("submission_documents", gold.get("documents", [])) + gold.get("contract_documents", [])
    return quals, docs


def _contact_metrics(gold: dict, result: ExtractionResult) -> dict:
    """정답 문의처와 예측을 1:1로 맞춘다. 이미 맞춘 정답과 같은 번호·주소를 또 낸 예측은 중복이라 오답으로 세지 않고 제외한다."""
    golds = gold.get("contacts")
    if golds is None:
        return {}
    gkeys = [contact_keys(g.get("phone", ""), g.get("email", "")) for g in golds]
    pkeys = [k for k in (contact_keys(c.phone, c.email) for c in result.contacts
                         if c.verification_status == "verified") if k]
    used: set[int] = set()
    tp = dup = 0
    for p in pkeys:
        free = next((j for j, g in enumerate(gkeys) if j not in used and g & p), None)
        if free is not None:
            used.add(free)
            tp += 1
        elif any(g & p for g in gkeys):
            dup += 1
    n_pred = len(pkeys) - dup
    return {"contact_tp": tp, "contact_n_gold": len(golds), "contact_n_pred": n_pred,
            "contact_recall": tp / len(golds) if golds else 0.0,
            "contact_precision": tp / n_pred if n_pred else 0.0}


def evaluate(gold: dict, result: ExtractionResult, candidates: list[Chunk],
             allow_draft: bool = False, notice_no: str | None = None) -> Metrics:
    if notice_no and not _same_notice(notice_no, gold.get("notice_no", "")):
        raise ValueError(f"gold set is for notice {gold.get('notice_no')!r}, not {notice_no!r}")
    if gold.get("status") != "reviewed" and not allow_draft:
        raise ValueError("gold set is not human-reviewed; refusing to report accuracy")
    quals, docs = gold_items(gold)
    golds = [("q", g) for g in quals] + [("d", g) for g in docs]
    preds = [("q", q.evidence_quote, q.verification_status, q) for q in result.qualifications] + \
            [("d", d.evidence_quote, d.verification_status, d) for d in result.documents]
    pairs = sorted(
        ((_best(p[1], g[1]), i, j)
         for i, p in enumerate(preds) for j, g in enumerate(golds)
         if p[0] == g[0] and p[2] == "verified" and _best(p[1], g[1]) > 0),
        reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    matched: list[tuple[int, int]] = []
    for _, i, j in pairs:
        if i not in used_p and j not in used_g:
            used_p.add(i)
            used_g.add(j)
            matched.append((i, j))
    st = [(preds[i][3].submission_stage == golds[j][1]["stage"]) for i, j in matched
          if golds[j][0] == "d" and golds[j][1].get("stage")]
    ss = [(preds[i][3].requirement_status == golds[j][1]["requirement_status"]) for i, j in matched
          if golds[j][1].get("requirement_status")]
    ignored = {i for i, p in enumerate(preds) if i not in used_p and
               any(_matches(p[1], u["quote"])
                   for u in [*gold.get("uncertain", []), *gold.get("other_conditions", [])])}
    tp = len(used_g)
    n_pred = len(preds) - len(ignored)
    fp = n_pred - tp
    fn = len(golds) - tp
    precision = tp / n_pred if n_pred else 0.0
    recall = tp / len(golds) if golds else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    # 정답 항목의 대표 인용문뿐 아니라 보조 인용문과 분리 언급도 후보 재현율에 반영한다.
    candidate_texts = [_n(c.text) for c in candidates]

    def gold_quotes(item: dict) -> list[str]:
        quotes = [item.get("quote", ""), *item.get("alt_quotes", [])]
        quotes += [m.get("quote", "") for m in item.get("mentions", [])]
        return [q for q in quotes if q]

    cand_hit = sum(
        1 for _, g in golds
        if any(_n(q) in text for q in gold_quotes(g) for text in candidate_texts)
    )
    verified = sum(1 for p in preds if p[2] == "verified")
    return Metrics(
        tp=tp, fp=fp, fn=fn, n_gold=len(golds), n_pred=n_pred,
        precision=precision, recall=recall, f1=f1,
        candidate_recall=cand_hit / len(golds) if golds else 0.0,
        evidence_accuracy=verified / len(preds) if preds else 0.0,
        stage_accuracy=sum(st) / len(st) if st else None,
        status_accuracy=sum(ss) / len(ss) if ss else None,
        **_contact_metrics(gold, result),
    )
