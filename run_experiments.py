# 실험 A/B/C(+H)를 공고별 정답셋으로 돌려 비교표를 data/results/experiments.json 에 쓴다.
# 정답셋은 평가에만 쓴다: 공고번호로 data/gold/ 에서 찾고, 없는 공고는 추출만 하고 정확도는 내지 않는다.
import argparse
import json
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.evaluator import evaluate, find_gold, gold_items
from src.decision_filter import DecisionScores
from src.pipeline import CollectionError, run_pipeline

DEFAULT_URL = "https://bluejodal.kr/notices/2826322"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", default=DEFAULT_URL, help="comma-separated notice URLs")
    ap.add_argument("--gold", default=None, help="gold file (default: found by notice number in data/gold/)")
    ap.add_argument("--variants", default="A,B,C")
    ap.add_argument("--k", type=int, default=12)
    ap.add_argument("--thresholds", default="0.3,0.4,0.5,0.6,0.7")
    ap.add_argument("--draft", action="store_true", help="allow an unreviewed gold set (output labeled DRAFT)")
    a = ap.parse_args()
    load_dotenv(".env")
    rows = []
    evaluated: set[str] = set()
    n_gold_by_notice: dict[str, int] = {}
    for url in [u.strip() for u in a.urls.split(",") if u.strip()]:
        gold = None
        gold_loaded = False
        for v in a.variants.split(","):
            thrs = [float(t) for t in a.thresholds.split(",")] if v in ("B", "C") else [None]
            shared = None  # 임계값마다 필터 모델을 다시 부르지 않도록 첫 점수를 재사용한다
            for thr in thrs:
                t0 = time.time()
                try:
                    r = run_pipeline(url, v, k=a.k, threshold=thr, decision_scores=shared, reuse_parse=True)
                except CollectionError as e:
                    rows.append({"url": url, "variant": v, "status": "collection failed",
                                 "issues": [i.model_dump() for i in e.issues]})
                    print(url, "COLLECTION FAILED:", e)
                    break
                except (RuntimeError, ValueError, requests.RequestException) as e:
                    rows.append({"url": url, "variant": v, "threshold": thr, "status": "not run", "reason": str(e)})
                    print(v, thr, "NOT RUN:", e)
                    break
                if v in ("B", "C") and shared is None:
                    shared = DecisionScores(scores=r.decision_scores, calls=0, model=r.filter_model)
                if not gold_loaded:
                    path = Path(a.gold) if a.gold else find_gold(r.notice.notice_no)
                    gold = json.loads(path.read_text(encoding="utf-8")) if path else None
                    gold_loaded = True
                    if gold:
                        n_gold_by_notice[r.notice.notice_no] = sum(len(x) for x in gold_items(gold))
                row = {"url": url, "notice_no": r.notice.notice_no, "variant": v, "threshold": thr, "status": "ok",
                       "n_chunks": r.n_chunks, "n_candidates": len(r.candidates), "llm": r.llm.model_dump(),
                       "decision_calls": r.decision_calls, "filter_model": r.filter_model, "filter_tokens": r.filter_tokens,
                       "filter_cost_usd": r.filter_cost_usd, "decision_missing": r.warnings,
                       "candidate_ids": [c.chunk_id for c in r.candidates], "timings": r.timings,
                       "wall_seconds": round(time.time() - t0, 1), "issues": [i.model_dump() for i in r.issues]}
                if gold:
                    m = evaluate(gold, r.result, r.candidates, allow_draft=a.draft, notice_no=r.notice.notice_no)
                    row.update(gold_status=gold["status"], metrics=m.model_dump())
                    evaluated.add(r.notice.notice_no)
                    print(v, thr, f"P={m.precision:.2f} R={m.recall:.2f} F1={m.f1:.2f} cand_recall={m.candidate_recall:.2f}"
                          f" llm_s={r.llm.seconds:.0f} chunks={len(r.candidates)}/{r.n_chunks}")
                else:
                    row.update(gold_status="none", metrics=None)
                    print(v, thr, "no gold set for this notice: extraction only, no accuracy reported")
                rows.append(row)
                # 항목별 추출 결과는 직원 이름이 들어갈 수 있어 공개 저장소가 아니라 git 에 올라가지 않는 폴더에 둔다
                priv = Path("data/results/private")
                priv.mkdir(parents=True, exist_ok=True)
                (priv / f"items_{v}_{thr}.json").write_text(json.dumps(
                    {"notice": r.notice.model_dump(), "result": r.result.model_dump(),
                     "chunks": [{"chunk_id": c.chunk_id, "source": c.source.model_dump()} for c in r.candidates]},
                    ensure_ascii=False, indent=1), encoding="utf-8")
    out = {"n_notices": len(evaluated), "n_gold_by_notice": n_gold_by_notice,
           "n_gold": sum(n_gold_by_notice.values()),
           "gold_status": sorted({r.get("gold_status") for r in rows if r.get("gold_status")}), "rows": rows}
    Path("data/results").mkdir(parents=True, exist_ok=True)
    Path("data/results/experiments.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
