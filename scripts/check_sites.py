# 서로 다른 사이트의 URL 로 같은 파이프라인을 끝까지 돌려 URL별 결과를 표로 낸다. 접근 제한은 우회하지 않는다.
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import CollectionError, run_pipeline


def check(url: str) -> dict:
    t0 = time.time()
    row: dict = {"url": url.split("&utm_")[0].split("?utm_")[0]}
    try:
        r = run_pipeline(url, "C", max_llm_chunks=40, time_budget_s=float(os.environ.get("CHECK_BUDGET_S", "400")), llm_batch=True)  # 큰 공고는 처리량·시간 상한을 둔다
    except CollectionError as e:
        row.update(collected=False, failed_stage="/".join(f"{i.stage}:{i.kind}" for i in e.issues),
                   reason="; ".join(i.message for i in e.issues))
        return row
    except Exception as e:  # noqa: BLE001 - 어느 단계에서 왜 멈췄는지 그대로 기록한다
        row.update(collected=True, failed_stage="filter/extract", reason=f"{type(e).__name__}: {str(e)[:160]}")
        return row
    n = r.notice
    ok_files = r.files
    by_type = Counter(Path(f).suffix.lower() or "(none)" for f in ok_files)
    q, d, o = r.result.qualifications, r.result.documents, r.result.other_conditions
    def has_pos(c):
        return bool(next((x for x in r.candidates if x.chunk_id == c.source_chunk_id), None))
    items = [*q, *d, *o]
    row.update(
        collected=True, adapter=r.adapter, title=n.title[:70], notice_no=n.notice_no, agency=n.agency,
        posted=n.posted, deadline=n.deadline, links_found=len(n.attachments),
        downloaded=len(ok_files), file_types=dict(by_type), chunks=r.n_chunks,
        issues=[f"{i.stage}/{i.kind}: {i.subject[:40]} {i.message[:60]}" for i in r.issues],
        qualifications=len(q), documents=len(d), other_conditions=len(o),
        verified=sum(1 for x in items if x.verification_status == "verified"), items_total=len(items),
        position_kept=sum(1 for x in items if has_pos(x)),
        sample=[{"item": x.item, "status": x.requirement_status, "quote": x.evidence_quote[:60]} for x in q[:2]]
               + [{"doc": x.document_name, "stage": x.submission_stage, "quote": x.evidence_quote[:60]} for x in d[:2]],
        seconds=round(time.time() - t0, 1))
    return row


if __name__ == "__main__":
    load_dotenv(".env")
    out = [check(u) for u in sys.argv[1:]]
    path = Path("data/results/site_check.json")
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    keep = [r for r in old if r["url"] not in {o["url"] for o in out}]  # 이번에 다시 점검한 URL 만 교체하고 나머지는 유지한다
    path.write_text(json.dumps(keep + out, ensure_ascii=False, indent=1), encoding="utf-8")
    for row in out:
        print(json.dumps(row, ensure_ascii=False, indent=1))
