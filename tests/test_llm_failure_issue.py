# 추출 LLM 호출이 실패하면 빈 결과를 조용히 돌려주지 않고 처리 문제(issue)로 알린다
from unittest.mock import patch

from src import pipeline as P
from src.collector.models import CollectResult, NoticePage
from src.llm_extractor import LLMStats
from src.schemas import Chunk, ExtractionResult, Source


def _chunks(n):
    return [Chunk(chunk_id=f"c{i}", text="x" * 30, source=Source(filename="a.pdf", file_type="pdf")) for i in range(n)]


def _run(stats):
    ok = CollectResult(page=NoticePage(title="t", body_text=""), adapter="generic")
    with patch("src.pipeline.collect_notice", return_value=ok), \
         patch("src.pipeline.collect_chunks", return_value=(_chunks(3), ["a.pdf"])), \
         patch("src.pipeline.extract_per_chunk", return_value=(ExtractionResult(), stats)):
        return P.run_pipeline("http://x", "A")


def test_failed_llm_calls_are_reported_as_an_issue():
    r = _run(LLMStats(calls=3, errors=["Timeout (attempt 1): read timed out", "Timeout (attempt 2): x", "Timeout (attempt 3): x"]))
    bad = [i for i in r.issues if i.kind == "llm_failed"]
    assert len(bad) == 1 and "3번" in bad[0].message
    assert "Timeout" not in bad[0].message  # 오류 내용(키·주소 등)은 사용자에게 내보내지 않는다


def test_no_llm_issue_when_every_call_succeeds():
    r = _run(LLMStats(calls=1, prompt_tokens=100, completion_tokens=50))
    assert [i for i in r.issues if i.kind == "llm_failed"] == []
