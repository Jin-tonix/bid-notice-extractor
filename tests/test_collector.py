# 사이트 독립 수집기 테스트: 어댑터 선택, 일반 HTML 구조 3종, 실패 유형 구분 (HTTP는 가짜, 단위 테스트에서만)
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.collector.bluejodal import BlueJodalAdapter
from src.collector.collect import collect_notice, pick_adapter
from src.collector.generic import GenericHtmlAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "notice_2826322.html"

TABLE_PAGE = """<html><head><title>○○시 물품 입찰공고</title></head><body><h1>사무용 PC 구매 입찰공고</h1>
<table><tr><th>공고번호</th><td>2026-0412-00</td><th>발주기관</th><td>○○시청</td></tr>
<tr><th>게시일</th><td>2026-11-20</td><th>입찰마감일시</th><td>2026-11-30 10:00</td></tr></table>
<p>첨부파일</p><ul><li><a href="/files/notice.pdf">공고문.pdf</a></li>
<li><a href="/bbs/download.do?fileId=77&name=spec.hwp">규격서.hwp</a></li></ul>
""" + "<p>본문 내용 " + "입찰 참가 안내 " * 40 + "</p></body></html>"

DL_ATTR_PAGE = """<html><head><meta property="og:title" content="도로 보수 공사 입찰"></head><body><main>
<dl><dt>공고번호</dt><dd>R26-77</dd><dt>수요기관</dt><dd>○○도청</dd></dl>
<a href="https://cdn.example.org/get?id=9" download="견적요청서.xlsx">견적요청서</a>
<a href="mailto:a@b.kr">문의</a><a href="/about">소개</a></main>""" + "<p>" + "내용 " * 120 + "</p></body></html>"

JS_SHELL = '<html><head><title>app</title><script src="/bundle.js"></script></head><body><div id="root"></div></body></html>'
LOGIN_PAGE = ('<html><head><title>로그인</title></head><body><form action="/login"><input type="text" name="id">'
              '<input type="password" name="pw"><button>로그인</button></form></body></html>')
CAPTCHA_PAGE = '<html><head><title>확인</title></head><body><div class="g-recaptcha" data-sitekey="x"></div>' \
               '<p>로봇이 아님을 확인해 주세요</p></body></html>'


def _resp(status=200, body="", ctype="text/html; charset=utf-8", url="http://site.test/n/1"):
    r = MagicMock()
    r.status_code = status
    r.text = body
    r.content = body.encode()
    r.headers = {"content-type": ctype}
    r.url = url
    return r


def _collect(resp, render=None):
    with patch("src.collector.collect.requests.get", return_value=resp):
        return collect_notice("http://site.test/n/1", render=render)


def test_adapter_selection_by_domain():
    assert isinstance(pick_adapter("https://bluejodal.kr/notices/1"), BlueJodalAdapter)
    assert isinstance(pick_adapter("https://www.other.go.kr/x"), GenericHtmlAdapter)


def test_bluejodal_fixture_still_works_through_adapter():
    page = BlueJodalAdapter().parse(FIXTURE.read_text(encoding="utf-8"), "https://bluejodal.kr/notices/2826322")
    assert page.notice_no.startswith("R26BK01834757") and page.agency == "한국해양과학기술원"
    assert sorted(a.name.rsplit(".", 1)[1] for a in page.attachments) == ["pdf", "xlsx", "zip", "zip"]


def test_generic_table_layout_with_relative_links():
    page = GenericHtmlAdapter().parse(TABLE_PAGE, "http://site.test/n/1")
    assert page.title.startswith("사무용 PC") and page.notice_no == "2026-0412-00" and page.agency == "○○시청"
    urls = {a.url for a in page.attachments}
    assert "http://site.test/files/notice.pdf" in urls
    assert any("download.do" in u for u in urls) and len(page.attachments) == 2


def test_generic_definition_list_layout_and_download_attribute():
    page = GenericHtmlAdapter().parse(DL_ATTR_PAGE, "http://site.test/n/2")
    assert page.title == "도로 보수 공사 입찰" and page.notice_no == "R26-77" and page.agency == "○○도청"
    assert [a.name for a in page.attachments] == ["견적요청서.xlsx"]  # mailto, 일반 링크는 첨부가 아니다


def test_generic_does_not_hardcode_one_site():
    page = GenericHtmlAdapter().parse(TABLE_PAGE, "http://site.test/n/1")
    assert page.notice_no != "" and page.agency != ""  # 어떤 CSS selector·URL 패턴에도 의존하지 않는다


def test_login_page_is_reported_not_bypassed():
    res = _collect(_resp(body=LOGIN_PAGE))
    assert res.page is None and res.issues[0].kind == "login_required"


def test_http_401_and_403_and_captcha_and_404():
    assert _collect(_resp(401)).issues[0].kind == "login_required"
    assert _collect(_resp(403)).issues[0].kind == "access_blocked"
    assert _collect(_resp(200, CAPTCHA_PAGE)).issues[0].kind == "access_blocked"
    assert _collect(_resp(404)).issues[0].kind == "not_found"


def test_js_shell_uses_render_fallback_only_when_needed():
    render = MagicMock(return_value=TABLE_PAGE)
    res = _collect(_resp(body=JS_SHELL), render=render)
    assert render.call_count == 1 and res.used_playwright and res.page and len(res.page.attachments) == 2
    render2 = MagicMock(return_value=TABLE_PAGE)
    _collect(_resp(body=TABLE_PAGE), render=render2)
    assert render2.call_count == 0  # 일반 수집으로 충분하면 Playwright를 쓰지 않는다


def test_js_shell_with_failed_render_is_reported():
    def boom(url):
        raise RuntimeError("playwright not installed")
    res = _collect(_resp(body=JS_SHELL), render=boom)
    assert res.page is None and res.issues[0].kind == "render_failed" and "playwright" in res.issues[0].message


def test_direct_file_url_becomes_single_attachment():
    r = _resp(200, "%PDF-1.4", ctype="application/pdf", url="http://site.test/files/공고문.pdf")
    res = _collect(r)
    assert res.page and [a.name for a in res.page.attachments] == ["공고문.pdf"]


def test_invalid_url_and_network_error():
    assert collect_notice("not a url").issues[0].kind == "invalid_url"
    import requests
    with patch("src.collector.collect.requests.get", side_effect=requests.ConnectionError("x")):
        assert collect_notice("http://site.test/").issues[0].kind == "network_error"


def test_page_without_attachments_gets_a_warning_not_a_failure():
    html = "<html><head><title>공고</title></head><body><p>" + "본문 " * 200 + "</p></body></html>"
    res = _collect(_resp(body=html))
    assert res.page is not None and any(i.kind == "no_attachments_found" for i in res.issues)


def test_tracking_parameters_are_removed_before_request():
    from src.collector.collect import clean_url
    u = "https://ebid.kwater.or.kr/wq/index.do?tndrPbanno=B1&view=%2Fa.xml&utm_source=chatgpt.com&utm_medium=x&fbclid=9"
    assert clean_url(u) == "https://ebid.kwater.or.kr/wq/index.do?tndrPbanno=B1&view=%2Fa.xml"
    assert clean_url("https://a.kr/x?bbsSeq=1") == "https://a.kr/x?bbsSeq=1"


LABEL_TEXTNODE_PAGE = """<html><head><title>입찰공고 - 사업·공모 - 기관 포털</title>
<meta property="og:title" content="기관 포털"></head><body><h2>입찰 공고</h2>
<h3>[물품/공사] 어떤 사업 참여기업 모집을 위한 홍보물품 제작</h3>
<div><span>등록일</span> 2026-11-18 <span>마감일</span> 2026-11-24 <span>첨부파일</span>
<a href="/f/1.hwp">입찰공고문.hwp</a></div><p>""" + "본문 " * 200 + "</p></body></html>"


def test_value_that_is_a_text_node_after_the_label_is_read():
    page = GenericHtmlAdapter().parse(LABEL_TEXTNODE_PAGE, "http://site.test/n/3")
    assert page.posted == "2026-11-18" and page.deadline == "2026-11-24"


def test_specific_heading_beats_site_name_in_og_title():
    page = GenericHtmlAdapter().parse(LABEL_TEXTNODE_PAGE, "http://site.test/n/3")
    assert page.title.startswith("[물품/공사] 어떤 사업")


def test_notice_number_must_contain_a_digit():
    html = "<html><body><table><tr><th>공고번호</th><td>회원사업자등록번호</td></tr></table>" + "<p>" + "내용 " * 150 + "</p></body></html>"
    assert GenericHtmlAdapter().parse(html, "http://site.test/x").notice_no == ""


def test_spa_shell_without_notice_content_triggers_render_even_if_text_is_long():
    spa = ("<html><head><title>전자조달</title>" + "".join(f'<script src="/s{i}.js"></script>' for i in range(5)) +
           "</head><body><div id='root'>" + "로그인 회원가입 사이트맵 " * 60 + "</div></body></html>")
    render = MagicMock(return_value=TABLE_PAGE)
    res = _collect(_resp(body=spa), render=render)
    assert render.call_count == 1 and res.used_playwright and len(res.page.attachments) == 2


def test_static_page_with_notice_metadata_does_not_trigger_render():
    render = MagicMock(return_value=TABLE_PAGE)
    res = _collect(_resp(body=TABLE_PAGE), render=render)
    assert render.call_count == 0 and res.page is not None


INNER_VALUE_PAGE = """<html><head><title>입찰공고 - 사업·공모 - 한국관광산업포털 : 투어라즈</title>
<meta property="og:title" content="한국관광산업포털 투어라즈"></head><body><h2>KTO 입찰공고</h2>
<h3>[물품/공사] 노동자 휴가지원사업 참여기업 모집을 위한 홍보물품 제작</h3>
<div class="info"><span>담당부서 <strong>국민관광지원팀</strong></span> <span>등록일<strong>2026-11-18</strong></span>
<span>마감일<strong>2026-11-24</strong></span></div><a href="/f/1.hwp">입찰공고문.hwp</a><p>""" + "본문 " * 200 + "</p></body></html>"


def test_value_inside_the_same_tag_as_label():
    page = GenericHtmlAdapter().parse(INNER_VALUE_PAGE, "http://site.test/n/4")
    assert page.posted == "2026-11-18" and page.deadline == "2026-11-24"


def test_title_is_the_specific_heading_when_og_title_is_the_site_name_with_punctuation():
    page = GenericHtmlAdapter().parse(INNER_VALUE_PAGE, "http://site.test/n/4")
    assert page.title.startswith("[물품/공사] 노동자 휴가지원사업")


def test_agency_prefers_issuer_label_and_rejects_contact_person_values():
    html = ("<html><body><p>공고기관 담당자 함규정 공고기관 담당자 전화 051-663-8635</p>"
            "<table><tr><th>발주기관</th><td>한국주택금융공사</td></tr></table><p>" + "본문 " * 200 + "</p></body></html>")
    assert GenericHtmlAdapter().parse(html, "http://site.test/n/5").agency == "한국주택금융공사"
    only_contact = "<html><body><p>공고기관 담당자 함규정</p><p>" + "본문 " * 200 + "</p></body></html>"
    assert GenericHtmlAdapter().parse(only_contact, "http://site.test/n/6").agency == ""


def test_value_does_not_repeat_the_label_word():
    html = ("<html><body><div class='row'><span>발주기관</span> <b>발주기관 한국주택금융공사</b></div><p>" + "본문 " * 200 + "</p></body></html>")
    assert GenericHtmlAdapter().parse(html, "http://site.test/n/7").agency == "한국주택금융공사"


KWATER_LIKE = ("<html><head><title>전자조달시스템</title></head><body><div>입찰공고상세 [B5202603390] 공고내용으로 공고명(한글), 공고명(영문), "
               "공고번호, 발주계획번호, 게시일, 계약방법에 대한 표이다. 공고명(한글) (재공고)2026년 양구군 노후상수관망 정비사업 누수탐사용역 "
               "공고명(영문) 없음 공고번호 B5202603390 발주계획번호 P5202603842 게시일 2026-09-22 계약방법 제한경쟁 제한방법 중소기업</div><p>"
               + "본문 " * 150 + "</p></body></html>")


def test_label_that_first_appears_in_prose_does_not_hide_the_real_value():
    page = GenericHtmlAdapter().parse(KWATER_LIKE, "https://ebid.example.kr/x")
    assert page.notice_no == "B5202603390" and page.posted == "2026-09-22"


def test_title_label_is_used_when_the_page_states_the_notice_name():
    page = GenericHtmlAdapter().parse(KWATER_LIKE, "https://ebid.example.kr/x")
    assert page.title == "(재공고)2026년 양구군 노후상수관망 정비사업 누수탐사용역"
