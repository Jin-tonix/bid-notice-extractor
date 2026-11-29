# 실험 결과를 정적 웹 페이지용 web/data/result.json 으로 내보낸다. 공고문 PDF 에서 나온 항목만 공개한다.
import json
import re
from pathlib import Path

from src.collector.bluejodal import BlueJodalAdapter
from src.pipeline import collect_chunks

ROOT = Path(__file__).resolve().parent.parent
IN_PRICE, OUT_PRICE = 0.09e-6, 1.10e-6  # alibaba/qwen3-next-80b-a3b-instruct 표시 단가(USD/token)
VARIANT = "C"
THR = 0.5


def main() -> None:
    exp = json.loads((ROOT / "data/results/experiments.json").read_text(encoding="utf-8"))
    page = BlueJodalAdapter().parse((ROOT / "tests/fixtures/notice_2826322.html").read_text(encoding="utf-8"), "https://bluejodal.kr/notices/2826322")
    chunks, _ = collect_chunks(page, ROOT / "data" / "raw", [])
    notice_pdf = {c.source.filename for c in chunks if "공고문" in c.source.filename and c.source.file_type == "pdf"}
    where = {c.chunk_id: c for c in chunks if c.source.filename in notice_pdf}

    first_filter_cost: dict[str, float] = {}
    rows = []
    for r in exp["rows"]:
        if r["status"] != "ok":
            continue
        v = r["variant"]
        if r.get("filter_cost_usd"):
            first_filter_cost[v] = r["filter_cost_usd"]
    labels = {"A": "A 전체 chunk -> LLM", "B": "B BM25+벡터 -> 판단모델 -> LLM", "C": "C 전체 -> 판단모델 -> LLM"}
    for r in exp["rows"]:
        if r["status"] != "ok" or (r["variant"] != "A" and r["threshold"] != THR):
            continue
        m, l, t = r["metrics"], r["llm"], r["timings"]
        pre = t["fetch"] + t["download"] + t["parse"] + t["filter"]
        llm_cost = l["prompt_tokens"] * IN_PRICE + l["completion_tokens"] * OUT_PRICE
        rows.append({
            "variant": r["variant"], "label": labels[r["variant"]], "threshold": r["threshold"],
            "chunks_in": r["n_candidates"], "chunks_total": r["n_chunks"],
            "precision": m["precision"], "recall": m["recall"], "f1": m["f1"], "candidate_recall": m["candidate_recall"],
            "seconds_total": round(pre + l["seconds"], 1),
            "cost_usd": round(llm_cost + first_filter_cost.get(r["variant"], 0.0), 6),
        })
    best = next(r for r in exp["rows"] if r["variant"] == VARIANT and r["threshold"] == THR)
    items = best["items"]

    def loc(cid: str) -> str:
        c = where[cid]
        return f"공고문 PDF p.{c.source.page}"

    def pick(kind: str, name_key: str) -> list[dict]:
        out = []
        for it in items[kind]:
            if it["source_chunk_id"] not in where:  # ZIP 안 견적서·사양서 등은 개인 이름이 있을 수 있어 공개하지 않는다
                continue
            out.append({name_key: it.get("item") or it.get("document_name"), "status": it["requirement_status"],
                        "verification": it["verification_status"], "quote": it["evidence_quote"],
                        "location": loc(it["source_chunk_id"]),
                        **({"submitted_by": it.get("submitted_by")} if kind == "documents" else {})})
        return out

    out = {
        "notice": {"title": page.title, "agency": page.agency, "notice_no": page.notice_no,
                   "posted": page.posted, "deadline": page.deadline, "source_url": "https://bluejodal.kr/notices/2826322"},
        "run": {"variant": VARIANT, "variant_label": labels[VARIANT], "llm_model": "alibaba/qwen3-next-80b-a3b-instruct (Vercel AI Gateway)",
                "filter_model": "perplexity/pplx-decider-flash-v1.3 (판단 모델, Jev와 같은 계열)",
                "gold_status": exp["gold_status"], "n_notices": exp["n_notices"], "n_gold": exp["n_gold"],
                "generated_at": "2026-11-29"},
        "qualifications": pick("qualifications", "item"),
        "documents": pick("documents", "name"),
        "experiments": rows,
        "notes": [
            "정답셋이 아직 사람의 검토 전(draft)이라 정확도는 잠정치이고, 공고 1건 기준입니다.",
            "필터는 Jev(typesafe-ai/jev)가 아니라 같은 계열의 무료 구간 판단 모델입니다. Jev는 유료 크레딧이 필요해 측정하지 못했고, 공개 벤치마크에서 판단 모델들의 정확도 차이는 몇 점 수준입니다(제가 직접 비교한 것은 아닙니다).",
            "비용은 토큰 수에 표시 단가를 곱한 추정치입니다(필터 비용은 게이트웨이 보고값).",
            "ZIP 안 견적서와 제품사양서에서 나온 항목은 개인 이름이 포함될 수 있어 이 페이지에서 제외했습니다.",
            "근거 검증은 LLM이 아니라 Python이 합니다: 인용문이 인용한 chunk에 실제로 있고 파일명이 수집된 파일일 때만 검증됨입니다.",
        ],
    }
    (ROOT / "web/data/result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(out["qualifications"]), "qualifications,", len(out["documents"]), "documents,", len(rows), "experiment rows")


if __name__ == "__main__":
    main()
