# 웹 배포: 이미지 인식 모델로 OCR 할 때는 파일을 동시에 읽어 시간 상한 안에 끝낸다
import io
import threading
import time
from pathlib import Path
from unittest.mock import patch

from src import pipeline as P
from src.collector.models import NoticePage
from src.downloader import DownloadResult
from src.schemas import Chunk, Source


def _results(tmp_path, n):
    out = []
    for i in range(n):
        f = tmp_path / f"f{i}.pdf"
        f.write_bytes(b"%PDF-1.4")
        out.append(DownloadResult(name=f.name, path=f))
    return out


def _fake_parse(delay):
    def parse(path, idx, archive=None, **kw):
        time.sleep(delay)
        return [Chunk(chunk_id=f"doc_{idx:02d}_x", text=f"t{idx}", source=Source(filename=path.name, file_type="pdf"))], None
    return parse


def test_files_are_parsed_concurrently_but_chunks_keep_file_order(tmp_path, monkeypatch):
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.setenv("PARSE_PARALLEL", "4")
    gate = threading.Barrier(4, timeout=3)  # 네 파일이 동시에 들어와야 통과한다(순서대로면 BrokenBarrierError)

    def parse(path, idx, archive=None, **kw):
        gate.wait()
        return [Chunk(chunk_id=f"doc_{idx:02d}_x", text=f"t{idx}", source=Source(filename=path.name, file_type="pdf"))], None
    with patch("src.pipeline.parse_file", side_effect=parse):
        chunks, names = P.collect_chunks(NoticePage(title="t", body_text=""), tmp_path, [], _results(tmp_path, 4), [])
    assert [c.chunk_id for c in chunks] == ["doc_01_x", "doc_02_x", "doc_03_x", "doc_04_x"]
    assert names == ["f0.pdf", "f1.pdf", "f2.pdf", "f3.pdf"]


def test_paddle_backend_stays_sequential_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("PARSE_PARALLEL", raising=False)
    monkeypatch.delenv("OCR_BACKEND", raising=False)
    t0 = time.time()
    with patch("src.pipeline.parse_file", side_effect=_fake_parse(0.15)):
        P.collect_chunks(NoticePage(title="t", body_text=""), tmp_path, [], _results(tmp_path, 3), [])
    assert time.time() - t0 >= 0.4  # PaddleOCR 엔진은 한 번에 하나만 쓴다


def test_gateway_backend_defaults_to_parallel(tmp_path, monkeypatch):
    monkeypatch.delenv("PARSE_PARALLEL", raising=False)
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    gate = threading.Barrier(4, timeout=3)

    def parse(path, idx, archive=None, **kw):
        gate.wait()
        return [], None
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(NoticePage(title="t", body_text=""), tmp_path, [], _results(tmp_path, 4), [])


def test_issues_from_parallel_files_are_collected_in_file_order(tmp_path, monkeypatch):
    from src.collector.models import Issue
    monkeypatch.setenv("OCR_BACKEND", "gateway")
    monkeypatch.setenv("PARSE_PARALLEL", "4")

    def parse(path, idx, archive=None, **kw):
        time.sleep(0.3 - idx * 0.05)  # 뒤 파일이 먼저 끝나도 결과 순서는 파일 순서
        return [], Issue(stage="parse", kind="no_text", subject=path.name, message="")
    issues = []
    with patch("src.pipeline.parse_file", side_effect=parse):
        P.collect_chunks(NoticePage(title="t", body_text=""), tmp_path, [], _results(tmp_path, 3), issues)
    assert [i.subject for i in issues] == ["f0.pdf", "f1.pdf", "f2.pdf"]
