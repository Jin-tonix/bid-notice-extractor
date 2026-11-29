# Jev(Noul) 필터 테스트 (HTTP는 가짜)
from unittest.mock import MagicMock, patch

import pytest

from src.jev_filter import JevError, score_jev, select_jev
from src.schemas import Chunk, Source


def _chunks(n: int) -> list[Chunk]:
    return [Chunk(chunk_id=f"c{i}", text=f"text {i}", source=Source(filename="a.pdf", file_type="pdf"))
            for i in range(n)]


def _ok(answers: dict):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"answers": answers}
    return r


def _echo(url, headers=None, json=None, timeout=None):
    return _ok({qid: {"noul": 0.9} for qid in json["questions"]})


ENV = dict(base="http://x", key="k")


def test_batches_of_25_and_scores_by_chunk_id():
    with patch("src.jev_filter.requests.post", side_effect=_echo) as p:
        res = score_jev(_chunks(60), "ctx", batch=25, **ENV)
    assert p.call_count == 3 and res.calls == 3
    sizes = [len(c.kwargs["json"]["questions"]) for c in p.call_args_list]
    assert sizes == [25, 25, 10] and len(res.scores) == 60 and not res.missing


def test_missing_answers_are_reported_not_scored():
    def part(url, headers=None, json=None, timeout=None):
        return _ok({qid: {"noul": 0.8} for qid in list(json["questions"])[:-2]})
    with patch("src.jev_filter.requests.post", side_effect=part):
        res = score_jev(_chunks(10), "ctx", batch=25, **ENV)
    assert len(res.missing) == 2 and all(m not in res.scores for m in res.missing)


def test_auth_error_raises_and_gives_no_scores():
    r = MagicMock()
    r.status_code = 403
    r.text = "Free tier users do not have access"
    with patch("src.jev_filter.requests.post", return_value=r):
        with pytest.raises(JevError):
            score_jev(_chunks(3), "ctx", batch=25, **ENV)


def test_select_keeps_all_at_or_above_threshold_no_top_n():
    chunks = _chunks(8)
    scores = {c.chunk_id: 0.1 * i for i, c in enumerate(chunks)}  # 0.0 .. 0.7
    kept = select_jev(chunks, scores, threshold=0.3)
    assert [c.chunk_id for c in kept] == ["c3", "c4", "c5", "c6", "c7"]
