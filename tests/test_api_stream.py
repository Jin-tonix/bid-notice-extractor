# api/analyze.py 핸들러: 스트림을 쓰지 않으면 예전과 똑같이 한 번에 JSON, 쓰면 NDJSON. 사전 검사 오류는 어느 쪽이든 정상 HTTP 상태로 응답한다
import importlib
import json
import os
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import pytest


def _load_handler():
    """api/analyze.py 는 가져올 때 서버리스용 환경변수(내부망 차단, OCR 끔 등)를 설정한다. 다른 테스트가 영향받지 않게 가져오는 동안만 허용한다."""
    saved = dict(os.environ)
    try:
        return importlib.import_module("api.analyze").handler
    finally:
        os.environ.clear()
        os.environ.update(saved)


@pytest.fixture()
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _load_handler())
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


def _post(url, body, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "Content-Length": str(len(data))})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def _fake_run(payload, client, on_event=None):
    if on_event:
        on_event({"event": "stage", "name": "fetch", "state": "start"})
        on_event({"event": "stage", "name": "fetch", "state": "done", "seconds": 0.1})
    return {"ok": True, "qualifications": [{"item": "자격"}], "issues": []}


def test_without_stream_the_response_is_one_plain_json_exactly_as_before(server):
    with patch("src.service.precheck", return_value=None), patch("src.service.run", side_effect=_fake_run):
        status, ctype, body = _post(server, {"url": "https://example.org"})
    assert status == 200 and ctype.startswith("application/json")
    assert json.loads(body) == {"ok": True, "qualifications": [{"item": "자격"}], "issues": []}


def test_with_stream_the_response_is_ndjson_ending_in_the_same_body(server):
    with patch("src.service.precheck", return_value=None), patch("src.service.run", side_effect=_fake_run):
        status, ctype, body = _post(server, {"url": "https://example.org", "stream": True})
    assert status == 200 and ctype.startswith("application/x-ndjson")
    events = [json.loads(line) for line in body.decode().splitlines()]
    assert events[0] == {"event": "start"}
    assert [e["name"] for e in events if e["event"] == "stage"] == ["fetch", "fetch"]
    assert events[-1] == {"event": "result", "status": 200, "body": {"ok": True, "qualifications": [{"item": "자격"}], "issues": []}}


def test_precheck_failures_keep_their_real_http_status_even_when_streaming_was_requested(server):
    err = {"ok": False, "error": "access_code_required", "message": "접근 코드가 필요합니다.", "issues": []}
    with patch("src.service.precheck", return_value=err), patch("src.service.run") as run:
        for stream in (False, True):
            status, ctype, body = _post(server, {"url": "https://example.org", "stream": stream})
            assert status == 403 and ctype.startswith("application/json") and json.loads(body) == err
    assert run.call_count == 0  # 사전 검사에 걸리면 분석을 시작하지 않는다


def test_bad_request_bodies_are_rejected_before_any_stream_starts(server):
    status, ctype, body = _post(server, None, raw=b"not json")
    assert status == 400 and json.loads(body)["error"] == "bad_request"
    status, _, body = _post(server, None, raw=b"[1,2]")
    assert status == 400


def test_precheck_runs_once_per_request_so_the_rate_limit_is_not_double_counted(server):
    with patch("src.service.precheck", return_value=None) as pre, patch("src.service.run", side_effect=_fake_run):
        _post(server, {"url": "https://example.org", "stream": True})
        _post(server, {"url": "https://example.org"})
    assert pre.call_count == 2
