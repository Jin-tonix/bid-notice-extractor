# 판단 모델(Noul/predicate) 필터 테스트: Vercel /v1/decisions 형식, HTTP는 가짜
from unittest.mock import MagicMock, patch

import pytest

from src.decision_filter import DecisionError, score_decisions, select_decisions
from src.schemas import Chunk, Source


def _chunks(n: int) -> list[Chunk]:
    return [Chunk(chunk_id=f"c{i}", text=f"text {i}", source=Source(filename="a.pdf", file_type="pdf"))
            for i in range(n)]


def _ok(answers: list):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"answers": answers}
    return r


def _echo(url, headers=None, json=None, timeout=None):
    return _ok([{"type": "predicate", "name": q["name"], "probability": 0.9} for q in json["questions"]])


ENV = dict(base="http://x/v1", key="k", model="liquid/d1.2")


def test_batches_and_scores_by_chunk_id():
    with patch("src.decision_filter.requests.post", side_effect=_echo) as p:
        res = score_decisions(_chunks(45), "ctx", batch=20, **ENV)
    assert p.call_count == 3 and res.calls == 3
    assert p.call_args_list[0].args[0] == "http://x/v1/decisions"
    body = p.call_args_list[0].kwargs["json"]
    assert body["model"] == "liquid/d1.2" and body["input"] == "ctx"
    assert [len(c.kwargs["json"]["questions"]) for c in p.call_args_list] == [20, 20, 5]
    assert len(res.scores) == 45 and not res.missing


def test_missing_or_misnamed_answers_are_reported_not_scored():
    def part(url, headers=None, json=None, timeout=None):
        qs = json["questions"]
        ans = [{"type": "predicate", "name": q["name"], "probability": 0.8} for q in qs[:-2]]
        return _ok(ans)
    with patch("src.decision_filter.requests.post", side_effect=part):
        res = score_decisions(_chunks(10), "ctx", batch=20, **ENV)
    assert len(res.missing) == 2 and all(m not in res.scores for m in res.missing)


def test_refusal_bool_nan_and_non_dict_answers_not_scored():
    answers = [{"type": "refusal", "name": "c0"}, {"type": "predicate", "name": "c1", "probability": True},
               {"type": "predicate", "name": "c2", "probability": float("nan")}, "junk"]
    with patch("src.decision_filter.requests.post", return_value=_ok(answers)):
        res = score_decisions(_chunks(4), "ctx", batch=20, **ENV)
    assert res.scores == {} and sorted(res.missing) == ["c0", "c1", "c2", "c3"]


def test_auth_error_raises_and_gives_no_scores():
    r = MagicMock()
    r.status_code = 403
    r.text = "Free tier users do not have access"
    with patch("src.decision_filter.requests.post", return_value=r):
        with pytest.raises(DecisionError):
            score_decisions(_chunks(3), "ctx", batch=20, **ENV)


def test_bad_json_is_decision_error():
    r = MagicMock()
    r.status_code = 200
    r.json.side_effect = ValueError("no json")
    with patch("src.decision_filter.requests.post", return_value=r):
        with pytest.raises(DecisionError):
            score_decisions(_chunks(1), "ctx", **ENV)


def test_select_keeps_all_at_or_above_threshold_no_top_n():
    chunks = _chunks(8)
    scores = {c.chunk_id: 0.1 * i for i, c in enumerate(chunks)}
    kept = select_decisions(chunks, scores, threshold=0.3)
    assert [c.chunk_id for c in kept] == ["c3", "c4", "c5", "c6", "c7"]


def test_usage_and_cost_are_accumulated():
    def echo(url, headers=None, json=None, timeout=None):
        r = _echo(url, headers, json, timeout)
        r.json.return_value["usage"] = {"input_tokens": 100}
        r.json.return_value["provider_metadata"] = {"gateway": {"cost": "0.000002"}}
        return r
    with patch("src.decision_filter.requests.post", side_effect=echo):
        res = score_decisions(_chunks(45), "ctx", batch=20, **ENV)
    assert res.input_tokens == 300 and res.cost_usd == pytest.approx(0.000006)


def _status(code, headers=None):
    r = MagicMock()
    r.status_code = code
    r.text = "Rate limit exceeded"
    r.headers = headers or {}
    return r


def test_rate_limit_429_waits_and_retries():
    seq = [_status(429, {"retry-after": "7"}), _ok([{"type": "predicate", "name": "c0", "probability": 0.8}])]
    with patch("src.decision_filter.requests.post", side_effect=seq) as p, patch("src.decision_filter.time.sleep") as sl:
        res = score_decisions(_chunks(1), "ctx", batch=20, **ENV)
    assert p.call_count == 2 and res.scores == {"c0": 0.8}
    assert sl.call_args.args[0] >= 7  # Retry-After 를 지킨다


def test_rate_limit_that_never_clears_raises_decision_error():
    with patch("src.decision_filter.requests.post", return_value=_status(429)), patch("src.decision_filter.time.sleep"):
        with pytest.raises(DecisionError, match="429"):
            score_decisions(_chunks(1), "ctx", batch=20, **ENV)
