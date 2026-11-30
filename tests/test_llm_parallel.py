# 라이브 분석: chunk 묶음(batch)을 한 번에 하나씩이 아니라 동시에 보내 시간 상한 안에 끝낸다
import time
from unittest.mock import patch

from src import llm_extractor as L
from src.schemas import Chunk, ExtractionResult, Qualification, Source


def _chunks(n):  # chunk 하나가 batch 하나가 되도록 batch_chars 를 작게 준다
    return [Chunk(chunk_id=f"c{i}", text="x" * 50, source=Source(filename="a.pdf", file_type="pdf")) for i in range(n)]


def _q(i):
    return Qualification(item=f"item{i}", source_chunk_id=f"c{i}", evidence_quote=f"quote number {i} text")


def _fake(delay=0.25, fail=()):
    def call(batch, title, stats, retries, deadline=None):
        time.sleep(delay)
        stats.calls += 1
        stats.prompt_tokens += 100
        stats.completion_tokens += 10
        i = int(batch[0].chunk_id[1:])
        if i in fail:
            stats.errors.append(f"Timeout (attempt 1): batch {i}")
            return None
        return ExtractionResult(qualifications=[_q(i)])
    return call


def test_batches_run_concurrently_and_results_keep_batch_order():
    t0 = time.time()
    with patch.object(L, "_call", side_effect=_fake()):
        res, stats = L.extract(_chunks(4), "t", batch_chars=10)
    assert time.time() - t0 < 0.65  # 순서대로 보내면 1.0초 이상
    assert [q.item for q in res.qualifications] == ["item0", "item1", "item2", "item3"]
    assert stats.calls == 4 and stats.prompt_tokens == 400 and stats.completion_tokens == 40


def test_one_failed_batch_does_not_lose_the_others_and_its_error_is_kept():
    with patch.object(L, "_call", side_effect=_fake(fail={1})):
        res, stats = L.extract(_chunks(3), "t", batch_chars=10)
    assert [q.item for q in res.qualifications] == ["item0", "item2"]
    assert stats.errors == ["Timeout (attempt 1): batch 1"]


def test_duplicate_quotes_across_batches_are_merged_once():
    def dup(batch, title, stats, retries, deadline=None):
        stats.calls += 1
        return ExtractionResult(qualifications=[Qualification(item="same", source_chunk_id=batch[0].chunk_id,
                                                              evidence_quote="the very same quote text")])
    with patch.object(L, "_call", side_effect=dup):
        res, stats = L.extract(_chunks(3), "t", batch_chars=10)
    assert len(res.qualifications) == 1 and stats.calls == 3


def test_expired_deadline_skips_every_batch_and_counts_the_chunks():
    with patch.object(L, "_call", side_effect=_fake()) as call:
        res, stats = L.extract(_chunks(3), "t", batch_chars=10, deadline=time.time() - 1)
    assert call.call_count == 0 and stats.skipped_chunks == 3 and res.qualifications == []


def test_worker_count_is_limited_by_env(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    t0 = time.time()
    with patch.object(L, "_call", side_effect=_fake(delay=0.2)):
        L.extract(_chunks(3), "t", batch_chars=10)
    assert time.time() - t0 >= 0.55  # 동시 1개면 순서대로 돈다
