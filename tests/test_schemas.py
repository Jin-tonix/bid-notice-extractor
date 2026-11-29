# 스키마 검증 테스트
import pytest
from pydantic import ValidationError

from src.schemas import ExtractionResult, Qualification


def _q(**kw):
    base = dict(item="a", source_chunk_id="c1", evidence_quote="q")
    base.update(kw)
    return base


def test_rejects_bad_status():
    with pytest.raises(ValidationError):
        ExtractionResult(qualifications=[Qualification(**_q(requirement_status="maybe"))])


def test_default_verification_unchecked():
    assert Qualification(**_q()).verification_status == "unchecked"
