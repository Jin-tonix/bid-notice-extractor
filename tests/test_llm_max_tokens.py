# 라이브 분석에서 출력이 긴 빠른 모델을 쓸 수 있도록 응답 토큰 상한을 환경변수로 바꿀 수 있다(기본값은 그대로)
from unittest.mock import MagicMock, patch

import pytest

from src import llm_extractor as L


def _ok():
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "usage": {}}
    return r


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "gateway")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "k")


def _sent_max_tokens():
    with patch("src.llm_extractor.requests.post", return_value=_ok()) as post:
        L._chat([{"role": "user", "content": "x"}], "m")
    return post.call_args.kwargs["json"]["max_tokens"]


def test_default_max_tokens_is_unchanged(monkeypatch):
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    assert _sent_max_tokens() == L.MAX_OUTPUT_TOKENS == 4096


def test_env_overrides_max_tokens(monkeypatch):
    monkeypatch.setenv("LLM_MAX_TOKENS", "8000")
    assert _sent_max_tokens() == 8000


def test_bad_or_out_of_range_values_fall_back_to_the_default(monkeypatch):
    for bad in ("auto", "", "-5", "0", "999999999"):
        monkeypatch.setenv("LLM_MAX_TOKENS", bad)
        assert _sent_max_tokens() == 4096, bad
