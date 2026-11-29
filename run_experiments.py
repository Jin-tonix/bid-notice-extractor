# 실험 A/B/C(+H)를 같은 정답셋으로 돌려 비교표를 data/results/experiments.json 에 쓴다
import argparse
import json
import time
from pathlib import Path

from dotenv import load_dotenv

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
        for thr in thrs:
            t0 = time.time()
            try:
                r = run_pipeline(URL, v, k=a.k, threshold=thr)
            except RuntimeError as e:
                rows.append({"variant": v, "threshold": thr, "status": "not run", "reason": str(e)})
                print(v, thr, "NOT RUN:", e)
                break
            m = evaluate(gold, r.result, r.candidates, allow_draft=a.draft)
            rows.append({
                "variant": v, "threshold": thr, "status": "ok",
                "gold_status": gold["status"], "n_chunks": r.n_chunks, "n_candidates": len(r.candidates),
                "metrics": m.model_dump(), "llm": r.llm.model_dump(), "jev_calls": r.jev_calls,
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
