# 첨부 다운로드: 네트워크로 받는 부분만 동시에 하고, 파일 이름·검증·합계 상한·결과 순서는 순서대로 받을 때와 같다
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from src import downloader as D
from src.collector.models import AttachmentLink
from src.safefetch import FetchTimeout, TooLarge


def _resp(ctype="application/pdf", body=b"%PDF-1.4 x", status=200):
    r = MagicMock()
    r.status_code = status
    r.headers = {"content-type": ctype}
    r.content = body
    return r


def _pdf(i):
    return b"%PDF-1.4 http://x/" + str(i).encode()


def _links(n, same_name=False):
    return [AttachmentLink(name="a.pdf" if same_name else f"f{i}.pdf", url=f"http://x/{i}") for i in range(n)]


def test_files_are_fetched_concurrently_but_results_keep_link_order(tmp_path, monkeypatch):
    monkeypatch.setenv("DOWNLOAD_PARALLEL", "4")
    gate = threading.Barrier(4, timeout=3)  # 네 파일이 동시에 들어와야 통과한다(순서대로면 BrokenBarrierError)

    def get(url, **k):
        gate.wait()
        return _resp(body=b"%PDF-1.4 " + url.encode())
    with patch("src.downloader.safe_get", side_effect=get):
        res = D.download_all(_links(4), tmp_path)
    assert [r.name for r in res] == ["f0.pdf", "f1.pdf", "f2.pdf", "f3.pdf"]
    assert [r.path.read_bytes() for r in res] == [_pdf(i) for i in range(4)]


def test_duplicate_link_names_still_get_distinct_files(tmp_path):
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp(body=b"%PDF-1.4 " + url.encode())):
        res = D.download_all(_links(3, same_name=True), tmp_path)
    paths = [r.path for r in res]
    assert len({p.name for p in paths}) == 3 and [p.read_bytes() for p in paths] == [_pdf(i) for i in range(3)]


def test_one_failing_file_does_not_affect_the_others(tmp_path):
    def get(url, **k):
        if url.endswith("/1"):
            raise TooLarge("big")
        if url.endswith("/2"):
            raise FetchTimeout("slow")
        return _resp()
    with patch("src.downloader.safe_get", side_effect=get):
        res = D.download_all(_links(4), tmp_path)
    assert [bool(r.path) for r in res] == [True, False, False, True]
    assert [r.kind for r in res if not r.path] == ["download_failed", "download_failed"]
    assert [r.error for r in res if not r.path] == ["TooLarge", "FetchTimeout"]


def test_total_size_cap_still_drops_the_later_files_in_link_order(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_TOTAL_BYTES", 30)
    big = b"%PDF-1.4 " + b"x" * 11  # 20바이트
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp(body=big)), \
         patch("src.downloader.is_public_url", return_value=True):
        res = D.download_all(_links(3), tmp_path, strict=True)
    assert [bool(r.path) for r in res] == [True, False, False] and res[1].error == "첨부 합계 크기 상한 초과"


def test_file_count_cap_and_blocked_urls_behave_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_FILES", 2)
    calls = []
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: calls.append(url) or _resp()), \
         patch("src.downloader.is_public_url", side_effect=lambda u, strict=True: not u.endswith("/1")):
        res = D.download_all(_links(4), tmp_path, strict=True)
    assert [r.kind for r in res] == [None, "access_blocked", "download_failed", "download_failed"]
    assert calls == ["http://x/0"]  # 막힌 주소와 상한을 넘은 파일은 요청하지 않는다


def test_a_cached_file_is_not_fetched_again(tmp_path):
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp()) as g:
        D.download_all(_links(2), tmp_path)
        D.download_all(_links(2), tmp_path)
    assert g.call_count == 2


def test_progress_counts_finished_downloads(tmp_path):
    ev = []
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp()):
        D.download_all(_links(3), tmp_path, on_event=ev.append)
    prog = [e for e in ev if e["what"] == "files"]
    assert prog[0]["done"] == 0 and prog[0]["total"] == 3
    assert [e["done"] for e in prog][-1] == 3 and [e["done"] for e in prog] == sorted(e["done"] for e in prog)
    assert {e["stage"] for e in prog} == {"download"}


def test_a_failing_listener_does_not_break_downloads(tmp_path):
    def boom(e):
        raise RuntimeError("x")
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp()):
        res = D.download_all(_links(2), tmp_path, on_event=boom)
    assert all(r.path for r in res)


@pytest.mark.parametrize("raw,expected", [("auto", 4), ("", 4), ("0", 1), ("-3", 1), ("3", 3), ("8", 8), ("16", 8)])
def test_parallel_setting_is_clamped_and_bad_values_fall_back(monkeypatch, raw, expected):
    monkeypatch.setenv("DOWNLOAD_PARALLEL", raw)
    assert D._parallel() == expected


def test_header_based_names_are_assigned_in_the_same_order_as_sequential_downloads(tmp_path):
    # 확장자 없는 첫 링크가 응답 헤더로 a.pdf 를 받으면, 둘째 링크 a.pdf 는 a_2.pdf 가 된다(순서대로 받을 때와 같다)
    def get(url, **k):
        if url.endswith("/0"):
            return _resp(body=_pdf(0)) if False else _headers_resp(_pdf(0), 'attachment; filename="a.pdf"')
        return _resp(body=_pdf(1))
    links = [AttachmentLink(name="download.do", url="http://x/0"), AttachmentLink(name="a.pdf", url="http://x/1")]
    with patch("src.downloader.safe_get", side_effect=get):
        res = D.download_all(links, tmp_path)
    assert [r.path.name for r in res] == ["a.pdf", "a_2.pdf"]
    assert res[0].path.read_bytes() == _pdf(0) and res[1].path.read_bytes() == _pdf(1)


def _headers_resp(body, disposition):
    r = _resp(body=body)
    r.headers = {"content-type": "application/pdf", "content-disposition": disposition}
    return r


def test_total_cap_is_applied_in_link_order_even_when_a_later_file_finishes_first(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_TOTAL_BYTES", 30)
    release_first = threading.Event()
    body = b"%PDF-1.4 " + b"x" * 11

    def get(url, **k):
        if url.endswith("/0"):
            release_first.wait(2)  # 첫 파일이 가장 늦게 끝난다
        else:
            release_first.set() if url.endswith("/2") else None
        return _resp(body=body)
    with patch("src.downloader.safe_get", side_effect=get), patch("src.downloader.is_public_url", return_value=True):
        res = D.download_all(_links(3), tmp_path, strict=True)
    assert [bool(r.path) for r in res] == [True, False, False]


def test_results_keep_link_order_when_a_later_fetch_finishes_first(tmp_path):
    first_done = threading.Event()

    def get(url, **k):
        if url.endswith("/0"):
            first_done.wait(2)
        else:
            first_done.set()
        return _resp(body=_pdf(int(url[-1])))
    with patch("src.downloader.safe_get", side_effect=get):
        res = D.download_all(_links(3), tmp_path)
    assert [r.name for r in res] == ["f0.pdf", "f1.pdf", "f2.pdf"] and [r.path.read_bytes() for r in res] == [_pdf(i) for i in range(3)]


def test_unexpected_errors_still_propagate_out_of_download_all(tmp_path):
    def get(url, **k):
        raise ValueError("unexpected")
    with patch("src.downloader.safe_get", side_effect=get), pytest.raises(ValueError):
        D.download_all(_links(2), tmp_path)


def test_no_progress_events_fire_after_download_all_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("DOWNLOAD_PARALLEL", "4")
    ev = []
    release = threading.Event()

    def get(url, **k):
        if not url.endswith("/0"):
            release.wait(2)  # 나머지는 첫 파일 처리가 실패한 뒤에 끝난다
        return _resp(body=_pdf(0))
    with patch("src.downloader.safe_get", side_effect=get), \
         patch("pathlib.Path.write_bytes", side_effect=OSError("disk full")), pytest.raises(OSError):
        D.download_all(_links(4), tmp_path, on_event=ev.append)
    seen = len(ev)
    release.set()
    time.sleep(0.3)
    assert len(ev) == seen  # 실패한 뒤에는 더 알리지 않는다


def test_progress_counts_cached_blocked_and_fetched_links_toward_the_total(tmp_path):
    (tmp_path / "f0.pdf").write_bytes(b"%PDF-1.4 cached")  # 이미 받아 둔 파일
    ev = []

    def public(url, strict=True):
        return not url.endswith("/1")
    with patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp()), patch("src.downloader.is_public_url", side_effect=public):
        D.download_all(_links(3), tmp_path, strict=True, on_event=ev.append)
    prog = [(e["done"], e["total"]) for e in ev]
    assert prog[0] == (1, 3) and prog[-1] == (3, 3) and {t for _, t in prog} == {3}


def test_nothing_to_download_reports_nothing_odd(tmp_path):
    ev = []
    D.download_all([], tmp_path, on_event=ev.append)
    assert ev == []


def test_after_the_total_cap_later_files_are_not_fetched(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_TOTAL_BYTES", 30)
    monkeypatch.setenv("DOWNLOAD_PARALLEL", "1")
    calls = []
    body = b"%PDF-1.4 " + b"x" * 11

    def get(url, **k):
        calls.append(url)
        return _resp(body=body)
    with patch("src.downloader.safe_get", side_effect=get), patch("src.downloader.is_public_url", return_value=True):
        res = D.download_all(_links(6), tmp_path, strict=True)
    assert [bool(r.path) for r in res] == [True] + [False] * 5
    assert all(r.error == "첨부 합계 크기 상한 초과" for r in res[1:])
    assert len(calls) <= 2 * D._parallel() + 2 and len(calls) < 6  # 상한을 넘은 뒤로는 받지 않는다(미리 받아 둔 윈도우만큼만 요청된다)


def test_a_transient_429_is_retried_once_and_a_persistent_one_is_reported_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr("src.downloader.time.sleep", lambda s: None)
    seq = [_resp(status=429), _resp()]
    with patch("src.downloader.safe_get", side_effect=seq) as g:
        res = D.download_all(_links(1), tmp_path)
    assert res[0].path and g.call_count == 2
    with patch("src.downloader.safe_get", return_value=_resp(status=429)) as g:
        res = D.download_all(_links(1), tmp_path / "b")
    assert res[0].kind == "access_blocked" and res[0].error == "HTTP 429" and g.call_count == 2  # 한 번만 다시 시도한다


def test_public_url_checks_also_run_concurrently(tmp_path, monkeypatch):
    monkeypatch.setenv("DOWNLOAD_PARALLEL", "4")
    gate = threading.Barrier(4, timeout=3)

    def public(url, strict=True):
        gate.wait()  # 네 주소 검사가 동시에 들어와야 통과한다
        return True
    with patch("src.downloader.is_public_url", side_effect=public), patch("src.downloader.safe_get", side_effect=lambda url, **k: _resp()):
        res = D.download_all(_links(4), tmp_path, strict=True)
    assert all(r.path for r in res)
