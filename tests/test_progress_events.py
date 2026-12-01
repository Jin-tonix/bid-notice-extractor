# 진행 상황 표시: 실제로 끝난 단계와 실제로 센 값만 알리고, 분석 결과와 기존 호출 방식은 바꾸지 않는다
import json
import threading
import time
from unittest.mock import MagicMock, patch

from src import llm_extractor as L
from src import pipeline as P
from src import service, streaming
from src.collector.models import CollectResult, NoticePage
from src.downloader import DownloadResult
from src.decision_filter import DecisionScores, score_decisions
from src.ocr import OcrBudget
from src.schemas import Chunk, ExtractionResult, Qualification, Source


def _chunks(n, text="x" * 50):
    return [Chunk(chunk_id=f"c{i}", text=text, source=Source(filename="a.pdf", file_type="pdf")) for i in range(n)]


# ---- 파이프라인: 단계 시작·끝 ----

def _run_with_events(variant="C", events=None):
    page = NoticePage(title="t", body_text="")
    chunks = _chunks(4)

    def fake_collect(page_, raw, warnings, results, issues, on_event=None):
        if on_event:
            on_event({"event": "progress", "stage": "parse", "what": "files", "done": 1, "total": 1})
        return chunks, ["a.pdf"]

    def fake_score(cands, ctx, on_event=None, **k):
        if on_event:
            on_event({"event": "progress", "stage": "filter", "what": "calls", "done": 1, "total": 1})
        return DecisionScores(scores={c.chunk_id: 0.9 for c in cands}, model="m")

    def fake_extract(cands, title, batch_chars=0, deadline=None, on_event=None):
        if on_event:
            on_event({"event": "progress", "stage": "extract", "what": "calls", "done": 1, "total": 1})
        return ExtractionResult(qualifications=[Qualification(item="i", source_chunk_id="c0", evidence_quote="x" * 20)]), L.LLMStats(calls=1)
    with patch("src.pipeline.collect_notice", return_value=CollectResult(page=page, adapter="generic")), \
         patch("src.pipeline.download_all", return_value=[]), patch("src.pipeline.collect_chunks", side_effect=fake_collect), \
         patch("src.pipeline.score_decisions", side_effect=fake_score), patch("src.pipeline.extract", side_effect=fake_extract):
        return P.run_pipeline("http://x", variant, llm_batch=True, on_event=events.append if events is not None else None)


def test_every_stage_reports_start_then_done_in_order_with_its_real_duration():
    ev = []
    _run_with_events(events=ev)
    stages = [(e["name"], e["state"]) for e in ev if e["event"] == "stage"]
    assert stages == [(n, s) for n in ("fetch", "download", "parse", "filter", "extract", "validate") for s in ("start", "done")]
    assert all(isinstance(e["seconds"], float) and e["seconds"] >= 0 for e in ev if e["event"] == "stage" and e["state"] == "done")


def test_progress_from_inside_the_stages_is_forwarded_between_start_and_done():
    ev = []
    _run_with_events(events=ev)
    seq = [(e["event"], e.get("name") or e.get("stage"), e.get("state")) for e in ev]
    assert seq.index(("stage", "parse", "start")) < seq.index(("progress", "parse", None)) < seq.index(("stage", "parse", "done"))
    assert seq.index(("stage", "extract", "start")) < seq.index(("progress", "extract", None)) < seq.index(("stage", "extract", "done"))


def test_a_crashing_event_listener_never_breaks_the_analysis():
    calls = []

    def boom(e):
        calls.append(e)
        raise RuntimeError("listener down")
    with patch("src.pipeline.collect_notice", return_value=CollectResult(page=NoticePage(title="t", body_text=""), adapter="g")), \
         patch("src.pipeline.download_all", return_value=[]), patch("src.pipeline.collect_chunks", return_value=(_chunks(2), ["a.pdf"])), \
         patch("src.pipeline.extract_per_chunk", return_value=(ExtractionResult(), L.LLMStats())):
        r2 = P.run_pipeline("http://x", "A", on_event=boom)
    assert r2.n_chunks == 2
    assert [e["name"] for e in calls if e["event"] == "stage" and e["state"] == "done"] == ["fetch", "download", "parse", "filter", "extract", "validate"]


def test_without_a_listener_helpers_are_called_exactly_as_before():
    seen = {}

    def collect(page_, raw, warnings, results, issues):  # 예전 시그니처(콜백 인자 없음)
        seen["collect"] = True
        return _chunks(2), ["a.pdf"]

    def extract(cands, title, deadline=None):
        seen["extract"] = True
        return ExtractionResult(), L.LLMStats()
    with patch("src.pipeline.collect_notice", return_value=CollectResult(page=NoticePage(title="t", body_text=""), adapter="g")), \
         patch("src.pipeline.download_all", return_value=[]), patch("src.pipeline.collect_chunks", side_effect=collect), \
         patch("src.pipeline.extract_per_chunk", side_effect=extract):
        P.run_pipeline("http://x", "A")
    assert seen == {"collect": True, "extract": True}


# ---- 도우미: 실제로 센 값 ----

def test_file_parsing_reports_real_done_and_total_counts(tmp_path, monkeypatch):
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.setenv("PARSE_PARALLEL", "4")
    files = []
    for i in range(5):
        f = tmp_path / f"f{i}.pdf"
        f.write_bytes(b"%PDF-1.4")
        files.append(DownloadResult(name=f.name, path=f))
    ev = []

    def parse(path, idx, archive=None, **kw):
        time.sleep(0.02)
        return [], None
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(NoticePage(title="t", body_text=""), tmp_path, [], files, [], on_event=ev.append)
    prog = [e for e in ev if e.get("what") == "files"]
    assert prog[0]["done"] == 0 and prog[0]["total"] == 5  # 시작할 때 전체 파일 수를 알린다
    assert [e["done"] for e in prog] == sorted(e["done"] for e in prog) and prog[-1]["done"] == 5
    assert {e["total"] for e in prog} == {5}


def test_ocr_budget_reports_each_real_call_and_nothing_else():
    used = []
    b = OcrBudget(max_calls=3, deadline=time.time() + 60, on_use=used.append)
    assert b.take() and b.take() and b.take() and not b.take()
    assert used == [1, 2, 3]  # 한도에 걸려 건너뛴 호출은 세지 않는다


def test_judge_model_reports_one_progress_per_real_batch():
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {}
    resp.json.side_effect = lambda: {"answers": [], "usage": {}}
    ev = []
    with patch("src.decision_filter.requests.post", return_value=resp):
        score_decisions(_chunks(5), "ctx", batch=2, key="k", on_event=ev.append)
    assert [(e["done"], e["total"]) for e in ev if e["stage"] == "filter"] == [(1, 3), (2, 3), (3, 3)]


def test_extraction_reports_one_progress_per_finished_batch_even_when_one_fails():
    ev = []

    def call(batch, title, stats, retries, deadline=None):
        stats.calls += 1
        if batch[0].chunk_id == "c1":
            stats.errors.append("Timeout")
            return None
        return ExtractionResult()
    with patch.object(L, "_call", side_effect=call):
        L.extract(_chunks(3), "t", batch_chars=10, on_event=ev.append)
    prog = [e for e in ev if e["stage"] == "extract"]
    assert sorted(e["done"] for e in prog) == [1, 2, 3] and {e["total"] for e in prog} == {3}


# ---- 서비스·스트림: 결과는 그대로 ----

def _fake_pipeline_result():
    page = NoticePage(title="공고", agency="기관", notice_no="N1", body_text="")
    chunks = _chunks(2)
    res = ExtractionResult(qualifications=[Qualification(item="자격", source_chunk_id="c0", evidence_quote="x" * 20,
                                                         verification_status="verified")])
    return P.PipelineResult(notice=page, variant="C", n_chunks=2, candidates=chunks, result=res, llm=L.LLMStats(calls=1),
                            files=["a.pdf"], issues=[], adapter="generic")


def test_analysis_result_is_identical_with_and_without_a_listener(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.setenv("ANALYZE_PUBLIC", "1")
    monkeypatch.delenv("DEMO_CODE", raising=False)
    monkeypatch.setattr(service, "is_public_url", lambda *a, **k: True)
    heard = []

    def fake_pipeline(url, variant, **kw):
        if kw.get("on_event"):  # 진짜 파이프라인처럼 받은 리스너로 이벤트를 보낸다
            kw["on_event"]({"event": "stage", "name": "fetch", "state": "start"})
        return _fake_pipeline_result()
    with patch("src.service.run_pipeline", side_effect=fake_pipeline):
        plain = service.analyze({"url": "https://example.org/n"}, "1.1.1.1")
        listened = service.analyze({"url": "https://example.org/n"}, "1.1.1.2", on_event=heard.append)
    assert heard == [{"event": "stage", "name": "fetch", "state": "start"}]  # 리스너가 실제로 전달됨
    for out in (plain, listened):
        out["counts"].pop("seconds", None)
        out.pop("seconds", None)
    assert plain == listened and plain["ok"]


def test_stream_ends_with_exactly_one_result_event_carrying_the_status_and_body():
    lines = []

    def fake_run(payload, client, on_event=None):
        on_event({"event": "stage", "name": "fetch", "state": "start"})
        return {"ok": True, "qualifications": []}
    streaming.stream_analysis(fake_run, {"url": "u"}, "c", lines.append)
    events = [json.loads(b) for b in lines]
    assert events[0] == {"event": "start"} and events[1]["name"] == "fetch"
    assert events[-1] == {"event": "result", "status": 200, "body": {"ok": True, "qualifications": []}}
    assert sum(e["event"] == "result" for e in events) == 1
    assert all(b.endswith(b"\n") for b in lines)


def test_stream_reports_access_errors_with_their_http_status_and_unexpected_crashes_safely():
    lines = []
    streaming.stream_analysis(lambda p, c, on_event=None: {"ok": False, "error": "access_code_required", "message": "m", "issues": []},
                              {}, "c", lines.append)
    assert json.loads(lines[-1])["status"] == 403
    lines.clear()

    def crash(p, c, on_event=None):
        raise RuntimeError("secret internal detail")
    streaming.stream_analysis(crash, {}, "c", lines.append)
    last = json.loads(lines[-1])
    assert last["status"] == 422 and last["body"]["error"] == "internal_error" and "secret" not in json.dumps(last)


def test_a_client_that_disconnects_does_not_stop_the_analysis():
    done = []

    def write(b):
        raise BrokenPipeError

    def run(payload, client, on_event=None):
        on_event({"event": "stage", "name": "fetch", "state": "start"})
        on_event({"event": "stage", "name": "fetch", "state": "done", "seconds": 0.1})
        done.append("finished")
        return {"ok": True}
    streaming.stream_analysis(run, {}, "c", write)
    assert done == ["finished"]


def test_events_from_many_threads_are_written_as_whole_lines():
    chunks = []

    def split_write(b):  # 한 줄을 두 번에 나눠 쓰고 그 사이에 다른 스레드에 양보한다(쓰기 스레드가 하나가 아니면 줄이 섞인다)
        chunks.append(b[:5])
        time.sleep(0)
        chunks.append(b[5:])
    em = streaming.Emitter(split_write)
    ts = [threading.Thread(target=lambda i=i: [em.emit({"event": "stage", "i": i, "n": n}) for n in range(40)]) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    em.close()
    lines = b"".join(chunks).decode().splitlines()
    assert len(lines) == 320 and all(json.loads(x)["event"] == "stage" for x in lines)


def test_a_blocked_socket_never_blocks_the_analysis_threads():
    release = threading.Event()
    written = []

    def slow_write(b):
        release.wait(5)  # 느리거나 막힌 연결
        written.append(b)
    em = streaming.Emitter(slow_write, heartbeat_s=60)

    def producer():
        for n in range(2000):  # 쓰기가 막혀 있는 동안 분석 쪽이 계속 이벤트를 보낸다
            em.emit({"event": "progress", "n": n})
    t = threading.Thread(target=producer, daemon=True)
    t0 = time.time()
    t.start()
    t.join(2.0)
    finished_fast = not t.is_alive() and time.time() - t0 < 1.5  # 막히면 여기서 바로 실패한다(멈추지 않는다)
    release.set()
    t.join(5)
    em.close(timeout=5)
    assert finished_fast  # 분석 쪽은 기다리지 않고 바로 돌아온다
    assert written  # 풀린 뒤에는 쓴다(넘친 진행 이벤트는 버려질 수 있다)


def test_important_events_survive_while_progress_events_may_be_dropped():
    release = threading.Event()
    written = []

    def slow_write(b):
        release.wait(5)
        written.append(json.loads(b))
    em = streaming.Emitter(slow_write, heartbeat_s=60, maxsize=20)
    for n in range(500):
        em.emit({"event": "progress", "n": n})
    threading.Timer(0.3, release.set).start()
    em.emit({"event": "stage", "name": "extract", "state": "done", "seconds": 1.0})  # 단계 끝 이벤트는 잠깐 기다려서라도 넣는다
    em.close()
    assert {"event": "stage", "name": "extract", "state": "done", "seconds": 1.0} in written


def test_a_heartbeat_line_is_sent_while_the_analysis_is_quiet():
    lines = []
    release = threading.Event()

    def run(payload, client, on_event=None):
        release.wait(2)
        return {"ok": True}
    t = threading.Thread(target=streaming.stream_analysis, args=(run, {}, "c", lines.append, 0.05))
    t.start()
    time.sleep(0.4)
    release.set()
    t.join()
    events = [json.loads(b)["event"] for b in lines]
    assert events.count("ping") >= 2 and events[0] == "start" and events[-1] == "result"


def test_a_result_body_with_odd_types_still_produces_a_result_line():
    lines = []
    streaming.stream_analysis(lambda p, c, on_event=None: {"ok": True, "when": object.__new__(type("X", (), {}))}, {}, "c", lines.append)
    assert json.loads(lines[-1])["event"] == "result"


def test_run_receives_no_listener_argument_unless_there_is_one(monkeypatch):
    monkeypatch.setenv("ANALYZE_ENABLED", "1")
    monkeypatch.setenv("ANALYZE_PUBLIC", "1")
    monkeypatch.delenv("DEMO_CODE", raising=False)
    monkeypatch.setattr(service, "is_public_url", lambda *a, **k: True)
    with patch("src.service.run_pipeline", return_value=_fake_pipeline_result()) as rp:
        service.analyze({"url": "https://example.org/n"}, "9.9.9.1")
        assert "on_event" not in rp.call_args.kwargs
        service.analyze({"url": "https://example.org/n"}, "9.9.9.2", on_event=lambda e: None)
        assert "on_event" in rp.call_args.kwargs
