# 정답셋의 수량 기록과 문서 간 불일치(X1·X2)가 지워지거나 잘못 풀이되지 않는지 확인한다
import glob
import json
from pathlib import Path

import pytest

GOLD = Path(__file__).parent.parent / "data" / "gold" / "kiost_R26BK01834757.json"
RAW = Path(__file__).parent.parent / "data" / "raw"


def _gold() -> dict:
    return json.loads(GOLD.read_text(encoding="utf-8"))


def _ref(gold: dict, ext: str) -> dict:
    return next(r for r in gold["reference_documents"] if r["file"].endswith(ext))


def _spec(gold: dict, prefix: str) -> dict:
    return next(s for s in _ref(gold, ".zip")["specs"] if s["model"].startswith(prefix))


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _x(gold: dict, xid: str) -> dict:
    return next(c for c in gold["cross_document_conflicts"] if c["id"] == xid)


# ---- 1. X1·X2 ----

def test_x1_and_x2_exist_and_q4_requirement_is_untouched():
    g = _gold()
    assert [c["id"] for c in g["cross_document_conflicts"]] == ["X1", "X2"]
    q4 = next(q for q in g["participation_requirements"] if q["id"] == "Q4")
    assert "태블릿" in q4["quote"] and q4["requirement_status"] == "required"  # 공고문 요건은 그대로
    assert "X1" in q4["review_note"]
    assert "태블릿 품목 행이 없음" in _x(g, "X1")["xlsx_says"]


def test_x2_records_the_three_conflicting_sources_with_their_values():
    x2 = _x(_gold(), "X2")
    assert "수량 1" in x2["hwp_says"] and "단위 대" in x2["hwp_says"] and "빈 행" in x2["hwp_says"]
    assert "3EA" in x2["filename_says"]
    assert "수량 3" in x2["xlsx_says"] and "대응은 확인하지 못함" in x2["xlsx_says"]  # 어느 행인지 단정하지 않음


def test_x2_hwp_quantity_matches_the_spec_row_it_describes():
    spec = _spec(_gold(), "LG 그램 +view")
    assert spec["quantity"] == 1 and spec["unit"] == "대"
    assert "1번 행" in spec["quantity_source"] and "빈 행" in spec["quantity_source"]
    assert "3EA" in spec["member_file"]  # X2가 가리키는 바로 그 파일


def test_nothing_decides_which_quantity_is_final():
    g = _gold()
    assert "정하지 않" in _x(g, "X2")["review_note"] and "사람 확인" in _x(g, "X2")["review_note"]
    spec = _spec(g, "LG 그램 +view")
    assert "정하지 않" in spec["spec_sheet_qty_note"] and "사람 확인" in spec["spec_sheet_qty_note"]
    forbidden = ("3이어야", "1이 맞", "3이 맞", "최종 수량은", "수량 3으로 확정", "수량은 3으로 확정")
    texts = [*_strings(g["cross_document_conflicts"]), *_strings(_ref(g, ".zip")), *_strings(_ref(g, ".xlsx"))]
    assert [t for t in texts for f in forbidden if f in t] == []


# ---- 2. 수량의 의미 ----

def test_xlsx_d13_sum_is_arithmetic_not_equipment_count():
    xlsx = _ref(_gold(), ".xlsx")
    total = xlsx["total"]
    assert total["quantity"] == 28 and total["quantity_formula"] == "=SUM(D4:D12)"
    note = total["quantity_note"]
    assert "EA" in note and "SET" in note and "실제 장비 대수가 아님" in note
    assert sum(r["quantity"] for r in xlsx["rows"]) == 28  # 기록한 행의 수량을 더하면 D13과 같다
    assert {r["unit"] for r in xlsx["rows"]} == {"EA", "SET"}
    assert [r["row"] for r in xlsx["rows"] if r["unit"] == "SET"] == [12]
    claims = [t for t in _strings(xlsx) if "28대" in t and not any(neg in t for neg in ("아님", "않"))]
    assert claims == []  # '28대'는 부정문 안에서만 쓸 수 있다


def test_27u631atwin_is_three_sets_which_means_six_monitors():
    spec = _spec(_gold(), "27U631ATWIN")
    assert spec["quantity"] == 3 and spec["unit"].lower() == "set"
    assert "2대 1SET" in spec["model"]
    monitors_per_set = 2  # 품명 '2대 1SET'
    assert spec["quantity"] * monitors_per_set == 6
    assert "6대" in spec["quantity_note"] and "단위 set과 대를 구분" in spec["quantity_note"]


def test_spec_quantities_are_not_summed_across_mixed_units():
    zip_doc = _ref(_gold(), ".zip")
    assert {s["unit"] for s in zip_doc["specs"] if "unit" in s} >= {"set", "대", "식", "ea"}
    assert "합산하지 않음" in zip_doc["review_note"] and "6대" in zip_doc["review_note"]
    assert [t for t in _strings(zip_doc) if "수량 합" in t] == []  # 단위가 다른 수량을 더한 합계를 적지 않는다


# ---- 실제 원본 파일과 대조 (원본이 없으면 건너뜀) ----

XLSX = glob.glob(str(RAW / "*물품내역서*.xlsx"))


@pytest.mark.skipif(not XLSX, reason="raw XLSX not downloaded")
def test_gold_xlsx_rows_match_the_real_file():
    openpyxl = pytest.importorskip("openpyxl")
    ws = openpyxl.load_workbook(XLSX[0])["담당"]
    xlsx = _ref(_gold(), ".xlsx")
    assert ws["D13"].value == xlsx["total"]["quantity_formula"]
    assert ws["F13"].value == xlsx["total"]["price_formula"]
    real = {r: (ws.cell(r, 4).value, ws.cell(r, 5).value, ws.cell(r, 6).value) for r in range(4, 13)}
    gold = {r["row"]: (r["quantity"], r["unit"], r["estimated_price_krw"]) for r in xlsx["rows"]}
    assert gold == real
    assert sum(q for q, _, _ in real.values()) == xlsx["total"]["quantity"] == 28
    assert sum(p for _, _, p in real.values()) == xlsx["total"]["price_krw"]
    assert [r for r, (_, u, _) in real.items() if u == "SET"] == [12]
