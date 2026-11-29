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
    items = gold["qualifications"] + gold["documents"] + gold["uncertain"]
    missing = [i["label"] for i in items if _n(i["quote"]) not in text]
    assert missing == []
    assert gold["status"] in ("draft", "reviewed")
