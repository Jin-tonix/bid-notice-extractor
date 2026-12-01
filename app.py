# BidLens Streamlit UI: URL 입력 -> 분석 -> 참여자격/제출서류/원문 근거
import json
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from src.evaluator import evaluate, find_gold, gold_items
from src.pipeline import STEPS, CollectionError, run_pipeline
from src.schemas import contact_rows

load_dotenv(".env")
LABEL = {"fetch": "공고 페이지 수집", "download": "첨부파일 다운로드·압축 해제", "parse": "문서 파싱",
         "filter": "후보 필터링", "extract": "LLM 추출", "validate": "원문 근거 검증"}
VARIANTS = {"A": "A 전체 chunk -> LLM", "H": "H BM25+벡터 -> LLM", "B": "B BM25+벡터 -> 판단모델 -> LLM",
            "C": "C 전체 -> 판단모델 -> LLM (기본)"}

st.set_page_config(page_title="BidLens", layout="wide")
st.title("BidLens")
st.caption("AI 입찰공고 분석기 - 참여자격과 제출서류를 원문 근거와 함께 추출합니다.")

url = st.text_input("공고 URL", "https://bluejodal.kr/notices/2826322")
c1, c2, c3 = st.columns(3)
variant = c1.selectbox("방식", list(VARIANTS), index=list(VARIANTS).index("C"), format_func=VARIANTS.get)
k = c2.number_input("BM25+벡터 후보 수 k", 3, 60, 12)
thr = c3.slider("판단 모델 임계값", 0.1, 0.9, 0.5, 0.1)

if st.button("분석 시작", type="primary"):
    done: list[str] = []
    with st.status("분석 중...", expanded=True) as status:
        def on_step(name: str) -> None:
            done.append(name)
            st.write(f"완료: {LABEL[name]}")
        try:
            st.session_state["run"] = run_pipeline(url, variant, on_step, k=int(k), threshold=thr)
            status.update(label="분석 완료", state="complete")
        except CollectionError as e:  # 수집 실패는 단계와 사유를 구분해서 보여 주고 우회하지 않는다
            st.session_state.pop("run", None)
            status.update(label="수집 실패", state="error")
            for i in e.issues:
                st.error(f"[{i.stage} / {i.kind}] {i.subject}: {i.message}")
        except Exception as e:  # 실패는 성공처럼 보이지 않게 그대로 표시한다
            st.session_state.pop("run", None)
            status.update(label="분석 실패", state="error")
            st.error(f"{type(e).__name__}: {e}")

r = st.session_state.get("run")
if r:
    n = r.notice
    m = st.columns(5)
    m[0].metric("공고번호", n.notice_no)
    m[1].metric("첨부 파일", len(r.files))
    m[2].metric("전체 chunk", r.n_chunks)
    m[3].metric("추출 입력 chunk", len(r.candidates))
    m[4].metric("추출 시간(초)", round(r.llm.seconds))
    quals, docs = r.result.qualifications, r.result.documents
    tab = st.tabs(["요약", "참여자격", "제출서류", "기타 조건", "문의처", "원문 근거·평가"])
    with tab[0]:
        st.write(f"**{n.title}** / {n.agency} / 게시 {n.posted} / 마감 {n.deadline}")
        st.write(f"참여자격 {len(quals)}개, 제출서류 {len(docs)}개. 방식: {VARIANTS[r.variant]}")
        st.write(f"LLM 호출 {r.llm.calls}회, 토큰 입력 {r.llm.prompt_tokens} / 출력 {r.llm.completion_tokens}, "
                 f"판단 모델 호출 {r.decision_calls}회, API 비용 0원(로컬 모델)")
        st.json(r.timings)
        st.caption(f"수집 어댑터: {r.adapter}")
        for i in r.issues:  # 지원하지 않는 형식, 다운로드 실패 등을 파일명과 사유로 보여 준다
            st.warning(f"[{i.stage} / {i.kind}] {i.subject}: {i.message}")
        for w in r.llm.errors:
            st.warning(w)
    by_id = {c.chunk_id: c for c in r.candidates}

    def where(cid: str) -> str:
        c = by_id.get(cid)
        if not c:
            return "위치 없음"
        s = c.source
        pos = f"p.{s.page}" if s.page else (f"{s.sheet} {s.cell_range}" if s.sheet else s.file_type)
        return f"{s.archive + ' > ' if s.archive else ''}{s.filename} / {pos}"

    q_rows = [{"항목": q.item, "구분": q.requirement_status, "근거 검증": q.verification_status,
               "원문 인용": q.evidence_quote, "chunk": q.source_chunk_id,
               "위치": where(q.source_chunk_id)} for q in quals]
    d_rows = [{"서류": d.document_name, "구분": d.requirement_status, "제출 주체": d.submitted_by,
               "제출 시점": d.submission_stage, "제출 방법": d.submission_method, "근거 검증": d.verification_status, "원문 인용": d.evidence_quote, "chunk": d.source_chunk_id,
               "위치": where(d.source_chunk_id)} for d in docs]
    with tab[1]:
        st.dataframe(pd.DataFrame(q_rows), use_container_width=True) if q_rows else st.info("추출된 항목 없음")
    with tab[2]:
        st.dataframe(pd.DataFrame(d_rows), use_container_width=True) if d_rows else st.info("추출된 항목 없음")
    with tab[3]:
        oc_rows = [{"조건": c.condition, "분류": c.category, "근거 검증": c.verification_status,
                    "원문 인용": c.evidence_quote, "chunk": c.source_chunk_id, "위치": where(c.source_chunk_id)}
                   for c in r.result.other_conditions]
        st.dataframe(pd.DataFrame(oc_rows), use_container_width=True) if oc_rows else st.info("추출된 항목 없음")
    with tab[4]:
        ct_rows = [{"기관·부서": c["organization"], "담당자": c["name"], "전화": c["phone"], "이메일": c["email"], "용도": c["purpose"],
                    "근거 검증": c["verification"], "원문 인용": c["quote"], "위치": c["location"]}
                   for c in contact_rows(r.result.contacts, where)]
        st.dataframe(pd.DataFrame(ct_rows), use_container_width=True) if ct_rows else st.info("추출된 문의처 없음")
    with tab[5]:
        failed = [x for x in q_rows + d_rows if x["근거 검증"] != "verified"]
        if failed:
            st.error(f"근거 검증 실패 {len(failed)}개 - 직접 확인이 필요합니다")
            st.dataframe(pd.DataFrame(failed), use_container_width=True)
        for x in q_rows + d_rows:
            loc = x["위치"]
            st.text(f"{x.get('항목') or x.get('서류')} [{x['근거 검증']}]\n{loc}\n> {x['원문 인용']}")
        gold_path = find_gold(n.notice_no)  # 정답셋은 공고마다 따로 있고, 없는 공고는 정확도를 내지 않는다
        gold = json.loads(gold_path.read_text(encoding="utf-8")) if gold_path else None
        if gold is None:
            st.info("이 공고의 정답셋이 없어 정확도는 표시하지 않습니다. data/gold/ 에 이 공고의 정답셋을 추가하면 평가할 수 있습니다.")
        elif gold["status"] != "reviewed":
            st.info("이 공고의 정답셋이 아직 사람의 검토를 거치지 않아 정확도는 표시하지 않습니다.")
        else:
            st.caption(f"이 공고 1건, 정답 항목 {sum(len(x) for x in gold_items(gold))}개 기준(n=1). 다른 공고의 정확도는 보장하지 않습니다.")
            st.json(evaluate(gold, r.result, r.candidates, notice_no=n.notice_no).model_dump())
    out = {"qualifications": [{**q.model_dump(), "location": where(q.source_chunk_id)} for q in quals],
           "documents": [{**d.model_dump(), "location": where(d.source_chunk_id)} for d in docs]}
    st.download_button("JSON 다운로드", json.dumps(out, ensure_ascii=False, indent=1), "bidlens.json")
    st.download_button("CSV 다운로드", pd.DataFrame(q_rows + d_rows).to_csv(index=False), "bidlens.csv")
