# 실험 결과를 정적 웹 페이지용 web/data/result.json 으로 내보낸다. 공고문 PDF 에서 나온 항목만 공개한다(ZIP 안 견적서에는 개인 이름이 있을 수 있다).
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.schemas import Contact, contact_rows  # noqa: E402
IN_PRICE, OUT_PRICE = 0.09e-6, 1.10e-6  # alibaba/qwen3-next-80b-a3b-instruct 표시 단가(USD/token)
VARIANT, THR = "C", 0.5
LABELS = {"A": "A 전체 chunk -> LLM", "B": "B BM25+벡터 -> 판단모델 -> LLM", "C": "C 전체 -> 판단모델 -> LLM"}


def main() -> None:
    exp = json.loads((ROOT / "data/results/experiments.json").read_text(encoding="utf-8"))
    priv = json.loads((ROOT / f"data/results/private/items_{VARIANT}_{THR}.json").read_text(encoding="utf-8"))
    notice = priv["notice"]
    chunks = {c["chunk_id"]: c["source"] for c in priv["chunks"]}
    public_chunks = {cid for cid, s in chunks.items() if s["file_type"] == "pdf" and "공고문" in s["filename"]}

    first_filter_cost = {r["variant"]: r["filter_cost_usd"] for r in exp["rows"]
                         if r.get("status") == "ok" and r.get("filter_cost_usd")}
    # 필터 시간은 점수를 처음 매긴 실행(첫 임계값)에만 기록된다. 수집·파싱(OCR 포함)은 모든 방식에 같아서 시간 비교에서 뺀다
    first_filter_time = {}
    for r in exp["rows"]:
        if r.get("status") == "ok" and r["variant"] not in first_filter_time:
            first_filter_time[r["variant"]] = r["timings"]["filter"]
    rows = []
    for r in exp["rows"]:
        if r.get("status") != "ok" or not r.get("metrics") or (r["variant"] != "A" and r["threshold"] != THR):
            continue
        m, l, t = r["metrics"], r["llm"], r["timings"]
        pre = first_filter_time.get(r["variant"], 0.0)
        cost = l["prompt_tokens"] * IN_PRICE + l["completion_tokens"] * OUT_PRICE + first_filter_cost.get(r["variant"], 0.0)
        rows.append({"variant": r["variant"], "label": LABELS[r["variant"]], "threshold": r["threshold"],
                     "chunks_in": r["n_candidates"], "chunks_total": r["n_chunks"], "precision": m["precision"],
                     "recall": m["recall"], "f1": m["f1"], "candidate_recall": m["candidate_recall"],
                     "seconds_total": round(pre + l["seconds"], 1), "cost_usd": round(cost, 6)})

    def loc(cid: str) -> str:
        return f"{chunks[cid]['filename']} p.{chunks[cid]['page']}"

    res = priv["result"]
    quals = [{"item": q["item"], "status": q["requirement_status"], "verification": q["verification_status"],
              "evidence_match": q.get("evidence_match", "unchecked"), "quote": q["evidence_quote"], "location": loc(q["source_chunk_id"])}
             for q in res["qualifications"] if q["source_chunk_id"] in public_chunks]
    docs = [{"name": d["document_name"], "status": d["requirement_status"], "stage": d["submission_stage"],
             "submitted_by": d["submitted_by"], "verification": d["verification_status"],
             "evidence_match": d.get("evidence_match", "unchecked"),
             "quote": d["evidence_quote"], "location": loc(d["source_chunk_id"])}
            for d in res["documents"] if d["source_chunk_id"] in public_chunks]
    others = [{"condition": c["condition"], "category": c["category"], "verification": c["verification_status"],
               "evidence_match": c.get("evidence_match", "unchecked"),
               "quote": c["evidence_quote"], "location": loc(c["source_chunk_id"])}
              for c in res["other_conditions"] if c["source_chunk_id"] in public_chunks]
    contacts = contact_rows([Contact.model_validate(c) for c in res.get("contacts", [])
                             if c["source_chunk_id"] in public_chunks], loc)
    out = {
        "notice": {"title": notice["title"], "agency": notice["agency"], "notice_no": notice["notice_no"],
                   "posted": notice["posted"], "deadline": notice["deadline"],
                   "source_url": "https://bluejodal.kr/notices/2826322"},
        "run": {"variant": VARIANT, "variant_label": LABELS[VARIANT],
                "llm_model": "alibaba/qwen3-next-80b-a3b-instruct (Vercel AI Gateway)",
                "filter_model": "perplexity/pplx-decider-flash-v1.3 (판단 모델, Jev와 같은 계열)",
                "gold_status": exp["gold_status"][0] if exp["gold_status"] else "none",
                "n_notices": exp["n_notices"], "n_gold": exp["n_gold"], "generated_at": "2026-11-30"},
        "qualifications": quals, "documents": docs, "other_conditions": others, "contacts": contacts, "experiments": rows,
        "notes": [
            "정답셋이 아직 사람의 검토 전(draft)이라 정확도는 잠정치이고, 공고 1건 기준입니다.",
            "필터는 Jev(typesafe-ai/jev)가 아니라 같은 계열의 무료 구간 판단 모델입니다. Jev는 유료 크레딧이 필요해 측정하지 못했습니다.",
            "비용은 토큰 수에 표시 단가를 곱한 추정치입니다(필터 비용은 게이트웨이 보고값).",
            "ZIP 안 견적서와 제품사양서에서 나온 항목은 개인 이름이 포함될 수 있어 이 페이지에서 제외했습니다.",
            "근거 검증은 LLM이 아니라 Python이 합니다: 인용문이 인용한 chunk에 실제로 있고 파일명이 수집된 파일일 때만 검증됨입니다."],
    }
    (ROOT / "web/data/result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(quals), "qualifications,", len(docs), "documents,", len(others), "other,", len(rows), "experiment rows")


if __name__ == "__main__":
    main()
