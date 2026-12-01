# 정답셋 초안의 근거 인용문이 실제 원문에 있는지 확인
import glob
import json
import re
from pathlib import Path

import pytest

from src.chunker import build_chunks

GOLD = Path(__file__).parent.parent / "data" / "gold" / "kiost_R26BK01834757.json"
PDFS = glob.glob(str(Path(__file__).parent.parent / "data" / "raw" / "*공고문*.pdf"))


def _n(s: str) -> str:
    return re.sub(r"\s+", "", s)


@pytest.mark.skipif(not PDFS, reason="raw PDF not downloaded")
def test_gold_quotes_exist_in_source():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    text = _n(" ".join(c.text for c in build_chunks(Path(PDFS[0]), 1)))
    items = _all_items(gold)
    missing = [i["id"] for i in items if _n(i["quote"]) not in text]
    missing += [i["id"] for i in items for q in i.get("alt_quotes", []) if _n(q) not in text]
    missing += [i["id"] for i in items for m in i.get("mentions", []) if _n(m["quote"]) not in text]
    assert missing == []


def _all_items(gold):
    return (gold["participation_requirements"] + gold["submission_documents"]
            + gold["contract_documents"] + gold["other_conditions"] + gold["contacts"])


def test_gold_counts_ids_and_review_state():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    assert len(gold["participation_requirements"]) == 10
    assert len(gold["submission_documents"]) == 12
    assert len(gold["contract_documents"]) == 2
    ids = [i["id"] for i in _all_items(gold)]
    assert len(ids) == len(set(ids))
    assert gold["status"] == "reviewed" and gold["reviewed_by"]  # reviewed 로 바꿀 때는 누가 검토했는지 기록이 있어야 한다


def test_contract_documents_are_contract_execution_and_required():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    for d in gold["contract_documents"]:
        assert d["stage"] == "contract_execution" and d["requirement_status"] == "required"
        assert "입금" in d["note"]  # 물품대금은 납품 후 각 제품사양서별로 입금된다는 원문 메모


def test_buyer_product_reference_attachments_are_outside_gold_scope():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    assert "reference_documents" not in gold
    assert "cross_document_conflicts" not in gold
    q4 = next(q for q in gold["participation_requirements"] if q["id"] == "Q4")
    assert "태블릿" in q4["quote"] and "review_note" not in q4
