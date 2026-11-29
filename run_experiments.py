# 실험 A/B/C(+H)를 같은 정답셋으로 돌려 비교표를 data/results/experiments.json 에 쓴다
import argparse
import json
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.jev_filter import JevScores

from src.evaluator import evaluate
from src.pipeline import run_pipeline

URL = "https://bluejodal.kr/notices/2826322"
GOLD = Path("data/gold/kiost_R26BK01834757.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="A,H,B,C")
    ap.add_argument("--k", type=int, default=12)
    ap.add_argument("--thresholds", default="0.3,0.4,0.5,0.6,0.7")
    ap.add_argument("--draft", action="store_true", help="allow an unreviewed gold set (output labeled DRAFT)")
    a = ap.parse_args()
    load_dotenv(".env")
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    rows = []
    for v in a.variants.split(","):
        thrs = [float(t) for t in a.thresholds.split(",")] if v in ("B", "C") else [None]
        shared = None  # 임계값마다 Jev를 다시 부르지 않도록 첫 점수를 재사용한다
        for thr in thrs:
            t0 = time.time()
            try:
                r = run_pipeline(URL, v, k=a.k, threshold=thr, jev_scores=shared)
                if v in ("B", "C") and shared is None:
                    shared = JevScores(scores=r.jev_scores, calls=0, model=r.filter_model)
            except (RuntimeError, ValueError, requests.RequestException) as e:
                rows.append({"variant": v, "threshold": thr, "status": "not run", "reason": str(e)})
                print(v, thr, "NOT RUN:", e)
                break
            m = evaluate(gold, r.result, r.candidates, allow_draft=a.draft)
            rows.append({
                "variant": v, "threshold": thr, "status": "ok",
                "gold_status": gold["status"], "n_chunks": r.n_chunks, "n_candidates": len(r.candidates),
                "metrics": m.model_dump(), "llm": r.llm.model_dump(), "jev_calls": r.jev_calls, "filter_model": r.filter_model, "filter_tokens": r.filter_tokens, "filter_cost_usd": r.filter_cost_usd, "jev_missing": r.warnings,
                "candidate_ids": [c.chunk_id for c in r.candidates], "items": r.result.model_dump(),
                "timings": r.timings, "wall_seconds": round(time.time() - t0, 1),
            })
            print(v, thr, f"P={m.precision:.2f} R={m.recall:.2f} F1={m.f1:.2f} cand_recall={m.candidate_recall:.2f}"
                  f" llm_s={r.llm.seconds:.0f} chunks={len(r.candidates)}/{r.n_chunks}")
    out = {"n_notices": 1, "n_gold": len(gold["qualifications"]) + len(gold["documents"]),
           "gold_status": gold["status"], "rows": rows}
    Path("data/results").mkdir(parents=True, exist_ok=True)
    Path("data/results/experiments.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
