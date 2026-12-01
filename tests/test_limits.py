# 공개 서비스 안전장치: 내부 주소 차단, OCR 사용 불가 표시, 처리량·시간 상한
import time
from unittest.mock import patch

import pytest

import src.pipeline as P
from src.chunker import parse_file
from src.collector.models import CollectResult, NoticePage
from src.llm_extractor import LLMStats
from src.netguard import is_public_url
from src.ocr import OcrUnavailable
from src.schemas import Chunk, ExtractionResult, Source


@pytest.mark.parametrize("url,expected", [
    ("http://8.8.8.8/x", True), ("https://1.1.1.1/", True),
    ("http://127.0.0.1/x", False), ("http://10.1.2.3/", False), ("http://192.168.0.1/", False),
    ("http://169.254.169.254/latest/meta-data", False), ("http://[::1]/", False), ("http://localhost:8080/", False),
    ("http://metadata.google.internal/", False), ("ftp://8.8.8.8/", False), ("", False), (None, False), ("x", False)])
def test_is_public_url_blocks_internal_targets(url, expected):
    assert is_public_url(url) is expected


def test_ocr_unavailable_is_reported_not_silently_skipped(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OcrUnavailable("OCR 이 꺼져 있습니다(OCR_ENABLED=0)")
    monkeypatch.setattr("src.chunker.recognize", boom)
    from PIL import Image
    f = tmp_path / "견적.png"
    Image.new("RGB", (50, 50)).save(f)
    chunks, issue = parse_file(f, 1)
    assert chunks == [] and issue.kind == "ocr_unavailable" and issue.subject == "견적.png"


def test_ocr_disabled_env_raises_unavailable(monkeypatch):
    from src import ocr
    monkeypatch.setenv("OCR_ENABLED", "0")
    monkeypatch.setattr(ocr, "_ENGINE", None)
    with pytest.raises(OcrUnavailable):
        ocr.get_paddle_engine()


def _chunks(n):
    return [Chunk(chunk_id=f"c{i}", text=f"본문 {i} 입찰 참가 자격 안내", source=Source(filename="a.pdf", file_type="pdf"))
            for i in range(n)]


def test_time_budget_stops_extraction_and_counts_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)

    def slow(chunks, title, batch_chars=0, retries=3):
        time.sleep(0.05)
        return ExtractionResult(), LLMStats(calls=1)
    with patch("src.pipeline.extract", side_effect=slow):
        res, stats = P.extract_per_chunk(_chunks(10), "t", deadline=time.time() + 0.12)
    assert 0 < stats.skipped_chunks < 10 and stats.calls < 10


def test_pipeline_reports_truncation_and_time_budget_as_issues():
    page = NoticePage(title="t", body_text="")
    ok = CollectResult(page=page, adapter="generic")

    def partial(chunks, title, deadline=None):
        return ExtractionResult(), LLMStats(skipped_chunks=4)
    with patch("src.pipeline.collect_notice", return_value=ok), \
         patch("src.pipeline.collect_chunks", return_value=(_chunks(9), ["a.pdf"])), \
         patch("src.pipeline.extract_per_chunk", side_effect=partial):
        r = P.run_pipeline("http://x", "A", max_llm_chunks=5, time_budget_s=30)
    kinds = [i.kind for i in r.issues]
    assert "llm_chunks_truncated" in kinds and "time_budget_exceeded" in kinds and len(r.candidates) == 5


def test_live_mode_batches_chunks_into_few_llm_calls():
    page = NoticePage(title="t", body_text="")
    ok = CollectResult(page=page, adapter="generic")
    calls = []

    def fake_extract(chunks, title, batch_chars=5000, retries=3, deadline=None):
        calls.append(len(chunks))
        return ExtractionResult(), LLMStats(calls=1)
    with patch("src.pipeline.collect_notice", return_value=ok), \
         patch("src.pipeline.collect_chunks", return_value=(_chunks(12), ["a.pdf"])), \
         patch("src.pipeline.extract", side_effect=fake_extract), \
         patch("src.pipeline.extract_per_chunk") as per_chunk:
        r = P.run_pipeline("http://x", "A", llm_batch=True, time_budget_s=30)
    assert calls == [12] and per_chunk.call_count == 0 and r.llm.calls == 1


def test_truncation_keeps_the_highest_scoring_chunks_in_document_order():
    from src.decision_filter import DecisionScores
    page = NoticePage(title="t", body_text="")
    ok = CollectResult(page=page, adapter="generic")
    chunks = _chunks(10)
    scores = DecisionScores(scores={c.chunk_id: s for c, s in zip(chunks, [.9, .1, .2, .95, .3, .8, .1, .1, .7, .6])}, calls=1, model="m")
    kept = []

    def fake(cs, title, deadline=None):
        kept.extend(c.chunk_id for c in cs)
        return ExtractionResult(), LLMStats()
    with patch("src.pipeline.collect_notice", return_value=ok), \
         patch("src.pipeline.collect_chunks", return_value=(chunks, ["a.pdf"])), \
         patch("src.pipeline.score_decisions", return_value=scores), \
         patch("src.pipeline.extract_per_chunk", side_effect=fake):
        r = P.run_pipeline("http://x", "C", threshold=0.0, max_llm_chunks=4)
    assert kept == ["c0", "c3", "c5", "c8"]  # 점수 상위 4개(0.9, 0.95, 0.8, 0.7)를 문서 순서대로
    assert "llm_chunks_truncated" in [i.kind for i in r.issues]
