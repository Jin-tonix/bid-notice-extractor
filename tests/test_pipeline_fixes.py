# 두 번째 리뷰 지적사항 재현 테스트
import re
from pathlib import Path
from unittest.mock import patch

import pytest

import src.pipeline as P
from src.collector.models import CollectResult, NoticePage
from src.decision_filter import DecisionError, DecisionScores
from src.llm_extractor import LLMStats
from src.parser import _section_key
from src.schemas import Chunk, ExtractionResult, Source

PAGE = NoticePage(title="t", agency="a", notice_no="R26BK1-000", body_text="", attachments=[])
CH = [Chunk(chunk_id=f"c{i}", text=f"본문 {i} 입찰참가자격 업체이어야 합니다", source=Source(filename="a.pdf", file_type="pdf"))
      for i in range(3)]


def _run(variant, **kw):
    with patch("src.pipeline.collect_notice", return_value=CollectResult(page=PAGE, adapter="generic")), \
         patch("src.pipeline.collect_chunks", return_value=(CH, ["a.pdf"])), \
         patch("src.pipeline.extract_per_chunk", return_value=(ExtractionResult(), LLMStats())):
        return P.run_pipeline("x", variant, **kw)


def test_unknown_variant_raises():
    with pytest.raises(ValueError):
        _run("Z")


def test_decision_unavailable_means_not_run_never_fake_scores():
    with patch("src.pipeline.score_decisions", side_effect=DecisionError("HTTP 403")):
        with pytest.raises(RuntimeError, match="not run"):
            _run("C")


def test_parse_timing_measured_separately():
    r = _run("A")
    assert set(r.timings) == {"fetch", "download", "parse", "filter", "extract", "validate"}


def test_preset_decision_scores_are_reused_without_calls():
    scores = DecisionScores(scores={"c0": 0.9, "c1": 0.1, "c2": 0.8}, calls=1)
    with patch("src.pipeline.score_decisions") as sj:
        r = _run("C", threshold=0.5, decision_scores=scores)
    assert sj.call_count == 0
    assert [c.chunk_id for c in r.candidates] == ["c0", "c2"]


def test_hwp_sections_sorted_numerically():
    names = ["Section10", "Section2", "Section1"]
    assert sorted(names, key=_section_key) == ["Section1", "Section2", "Section10"]
