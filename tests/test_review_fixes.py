# 최종 리뷰 지적사항 재현 테스트 (먼저 실패해야 한다)
import json
import zipfile
from unittest.mock import MagicMock, patch

import pytest

from src import pipeline as P
from src.downloader import download_all
from src.evaluator import evaluate
from src.evidence_validator import validate
from src.fetcher import AttachmentLink
from src.jev_filter import JevError, score_jev
from src.llm_extractor import LLMStats
from src.schemas import Chunk, ExtractionResult, Qualification, Source
from src.ziputil import extract_zip


def _chunk(cid="c1", text="소기업 확인서를 소지한 업체이어야 합니다."):
    return Chunk(chunk_id=cid, text=text, source=Source(filename="a.pdf", file_type="pdf"))


def test_failed_llm_call_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    bad = (ExtractionResult(), LLMStats(calls=3, errors=["ValueError (attempt 3)"]))
    with patch("src.pipeline.extract", return_value=bad) as ex:
        P.extract_per_chunk([_chunk()], "t")
        P.extract_per_chunk([_chunk()], "t")
    assert ex.call_count == 2  # 실패는 캐시하지 않고 다시 시도한다


def test_corrupt_cache_is_a_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    c = _chunk()
    p = P._cache_path("qwen3:1.7b", c, "t")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{broken", encoding="utf-8")
    with patch("src.pipeline.extract", return_value=(ExtractionResult(), LLMStats())) as ex:
        P.extract_per_chunk([c], "t")
    assert ex.call_count == 1


def test_cache_key_changes_with_prompt_and_title():
    c = _chunk()
    a = P._cache_path("m", c, "title A")
    assert a != P._cache_path("m", c, "title B")
    with patch("src.pipeline.SYSTEM_PROMPT", "other prompt"):
        assert a != P._cache_path("m", c, "title A")


def _resp(ctype, body):
    r = MagicMock()
    r.status_code = 200
    r.headers = {"content-type": ctype}
    r.content = body
    return r


def test_html_body_with_binary_content_type_rejected(tmp_path):
    link = AttachmentLink(name="a.zip", url="http://x/a")
    with patch("src.downloader.requests.get", return_value=_resp("application/octet-stream", b"<html>error</html>")):
        res = download_all([link], tmp_path)
    assert res[0].path is None and res[0].error


def test_cached_html_file_is_not_trusted(tmp_path):
    (tmp_path / "a.zip").write_bytes(b"<html>old error</html>")
    link = AttachmentLink(name="a.zip", url="http://x/a")
    with patch("src.downloader.requests.get", return_value=_resp("application/zip", b"PK\x03\x04rest")):
        res = download_all([link], tmp_path)
    assert res[0].path is not None and res[0].path.read_bytes().startswith(b"PK")


def test_path_in_link_name_is_sanitized(tmp_path):
    link = AttachmentLink(name="../../evil.pdf", url="http://x/a")
    with patch("src.downloader.requests.get", return_value=_resp("application/pdf", b"%PDF-1")):
        res = download_all([link], tmp_path / "raw")
    assert res[0].path is not None and (tmp_path / "raw") in res[0].path.parents


def test_bad_zip_is_a_warning_not_a_crash(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"PK\x03\x04not really a zip")
    with pytest.raises(ValueError):
        extract_zip(p, tmp_path / "out")


def test_utf8_zip_names_without_flag_decoded_first(tmp_path):
    name = "견적서.pdf"
    raw = name.encode("utf-8")
    p = tmp_path / "u.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("A" * len(raw), b"x")
    p.write_bytes(p.read_bytes().replace(b"A" * len(raw), raw))
    assert [q.name for q in extract_zip(p, tmp_path / "out")] == [name]


def test_verified_required_for_true_positive():
    gold = {"status": "reviewed", "qualifications": [{"label": "a", "quote": "소기업 확인서를 소지한 업체"}],
            "documents": [], "uncertain": []}
    q = Qualification(item="x", source_chunk_id="c1", evidence_quote="소기업 확인서를 소지한 업체",
                      verification_status="failed")
    m = evaluate(gold, ExtractionResult(qualifications=[q]), [])
    assert m.tp == 0


def test_jev_non_dict_answers_and_bool_rejected():
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"answers": {"c1": {"noul": True}, "c2": {"noul": float("nan")}}}
    chunks = [_chunk("c1"), _chunk("c2")]
    with patch("src.jev_filter.requests.post", return_value=r):
        res = score_jev(chunks, "ctx", base="http://x", key="k")
    assert res.scores == {} and sorted(res.missing) == ["c1", "c2"]


def test_jev_bad_json_is_jev_error():
    r = MagicMock()
    r.status_code = 200
    r.json.side_effect = ValueError("no json")
    with patch("src.jev_filter.requests.post", return_value=r):
        with pytest.raises(JevError):
            score_jev([_chunk()], "ctx", base="http://x", key="k")


def test_validator_rejects_very_short_quote():
    ch = _chunk(text="가 나 다 라 마 바 사")
    q = Qualification(item="x", source_chunk_id="c1", evidence_quote="가")
    res = validate(ExtractionResult(qualifications=[q]), [ch], {"a.pdf"})
    assert res.qualifications[0].verification_status == "failed"


def test_per_chunk_mode_forces_source_chunk_id(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE", tmp_path)
    q = Qualification(item="x", source_chunk_id="invented", evidence_quote="소기업 확인서를 소지한 업체")
    with patch("src.pipeline.extract", return_value=(ExtractionResult(qualifications=[q]), LLMStats())):
        res, _ = P.extract_per_chunk([_chunk("real")], "t")
    assert res.qualifications[0].source_chunk_id == "real"
