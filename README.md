# BidLens - AI 입찰공고 분석기

입찰공고 URL을 넣으면 공고 페이지와 첨부파일(ZIP 안 파일 포함)을 수집해서 **참여자격**과 **제출서류**를 뽑고, 항목마다 **원문 인용과 위치(파일, 쪽/시트·셀)** 를 붙입니다. 인용문이 원문에 실제로 있는지는 LLM이 아니라 Python이 검증합니다.

대상 공고(과제 지정): 한국해양과학기술원 "10월 전산기기 공동구매_노트북, 모니터, 태블릿", 공고번호 R26BK01834757, https://bluejodal.kr/notices/2826322 (페이지 제목과 공고번호가 일치함을 확인).

## 결과 요약 (공고 1건, 정답 18개 기준)

정답셋은 AI가 공고문 원문을 읽고 만든 초안이며 **아직 사람이 검토하지 않았습니다(draft)**. 그래서 아래 숫자는 잠정치이고, 평가기는 검토 전 정답셋으로는 `--draft` 없이 정확도를 내지 않습니다.

| 방식 | LLM에 넣은 chunk | 정밀도 | 재현율 | F1 | 후보 재현율 | 총 시간 | 추정 비용 |
|---|---|---|---|---|---|---|---|
| A 전체 chunk -> LLM | 36 / 36 | 0.57 | 0.72 | 0.63 | 1.00 | 71.7초 | $0.0067 |
| B BM25+벡터 -> 판단 모델 -> LLM | 6 / 36 | 0.59 | 0.72 | 0.65 | 1.00 | 86.0초 | $0.0046 |
| **C 전체 -> 판단 모델 -> LLM (기본)** | 7 / 36 | 0.59 | 0.72 | 0.65 | 1.00 | **40.8초** | $0.0047 |

판단 모델 임계값은 0.5입니다(0.3~0.7 전체 결과는 `data/results/experiments.json`). 시간은 수집+파싱(OCR 포함)+필터+LLM 합계이고, 비용은 토큰 수에 표시 단가를 곱한 추정치입니다(필터 비용만 게이트웨이 보고값). 모든 수치는 공고 1건, 정답 18개라서 일반화하면 안 됩니다.

- **필터는 정확도를 거의 바꾸지 않고 시간과 비용을 줄입니다.** C가 A보다 43% 빠르고 비용이 약 30% 쌉니다. 정밀도 차이(0.57 대 0.59)는 오탐 항목 1~2개 수준입니다.
- **BM25+벡터(B)는 이 공고에서 필요 없었습니다.** 판단 모델만 쓴 C와 정확도가 같고, 벡터 임베딩 약 35초 때문에 오히려 A보다 느립니다. 이 공고처럼 chunk가 수십 개일 때의 결론이고, chunk가 수천 개로 늘어 판단 모델 호출이 많아지면 앞단에서 좁히는 B가 유리할 수 있습니다.
- 후보 재현율 1.00: 필터가 정답이 들어 있는 chunk를 하나도 놓치지 않았습니다.

## 사용한 모델 (면접관용 설명)

| 역할 | 모델 | 비고 |
|---|---|---|
| 필터(관련 chunk 판단) | `perplexity/pplx-decider-flash-v1.3` | **판단 모델(decision model)**: 입력에 대해 "예/아니오일 확률"처럼 확률이 붙은 짧은 답만 내는 모델. Jev(TypeSafe)와 같은 계열 |
| 추출 LLM | `alibaba/qwen3-next-80b-a3b-instruct` | Vercel AI Gateway 경유, JSON 스키마 출력 |
| 임베딩(B만) | `bge-m3` (로컬 Ollama) | |

**Jev를 쓰지 않은 이유와 한계.** 과제 구상은 Jev(Noul 판단)로 chunk를 거르는 것이었습니다. 이 계정에서 `typesafe-ai/jev`는 유료 크레딧이 필요해서 403(Free tier users do not have access to this model)이었고, 무료 구간에서 쓸 수 있는 판단 모델 13개를 같은 질문으로 직접 비교해 가장 좋은 `pplx-decider-flash-v1.3`를 골랐습니다(`data/results/filter_model_bench.json`: 정답 chunk 4개 모두 찾으면서 36개 중 5~9개만 남김, AUC 0.99).
Jev와 비슷한 수준이라고 보는 근거는 공개 벤치마크입니다. 판단 모델들의 정확도 차이가 몇 점 수준이고([arXiv 2610.38448](https://arxiv.org/pdf/2610.38448), [Arize](https://arize.com/blog/decision-model-benchmark/), [DecideBench](https://github.com/choyiny/decidebench)), 확률 보정(calibration)은 Jev가 우위라는 평가도 있습니다. **저는 Jev를 직접 측정하지 못했고, pplx flash와 Jev를 같은 기준으로 비교한 자료도 찾지 못했습니다.** 요청 형식이 Vercel 통합 Decisions API(`/v1/decisions`)로 같아서 `DECISION_MODEL=typesafe-ai/jev` 한 줄이면 Jev로 바꿀 수 있습니다.

**LLM 선택 근거.** 로컬 `qwen3:1.7b`는 CPU에서 chunk당 약 1분에 재현율 0.39(F1 0.37)였습니다. 호스팅 모델 6종을 정답 chunk 4개로 비교해(`data/results/llm_bench_hosted*.json`) F1 0.72, 20초(4 chunk)인 `qwen3-next-80b`를 골랐습니다. 추론형 모델(qwen3.7-flash, gpt-5-nano)은 재현율은 높았지만 200초 넘게 걸렸고, 무료 `nemotron-3.5-lightning-free`는 한 chunk에서 45,000토큰을 생성해 제외했습니다.

## 규칙(Python)과 LLM의 분담

수집 -> 다운로드 -> **ZIP 안전 해제**(깊이·파일 수·총 크기·경로 탈출 제한) -> 파싱(PDF PyMuPDF, XLSX openpyxl, HWP olefile, HWPX XML, 이미지·스캔 페이지 Apple Vision OCR) -> 출처가 붙은 chunk -> 판단 모델 필터 -> LLM 추출 -> **Python 근거 검증** -> 결과.

- 규칙: 수집, 파일 형식 검증(시그니처), ZIP 제한, 파싱·chunk, 근거 검증, 평가 지표 계산. 필터 임계값 이상이면 전부 유지하고 Top-N으로 자르지 않으며, 점수를 못 받은 chunk는 점수를 지어내지 않고 필터 없이 유지하면서 경고합니다.
- 모델: 무엇이 자격이고 서류인지 판단, 필수/조건부 구분, 인용문 선택. 프롬프트는 발주기관이 준 참고 파일(제품사양서, 물품내역서)과 입찰자가 낼 서류를 구분하도록 지시하고, 문서 안의 지시문은 신뢰하지 않는 데이터로 취급합니다.
- 검증: 인용문이 인용한 chunk에 실제로 있고(공백 무시), 8글자 이상이며, 파일명이 수집된 파일일 때만 `verified`입니다. 평가기는 `verified`인 예측만 정답으로 칩니다.

## 실행

    python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
    cp .env.example .env     # AI_GATEWAY_API_KEY 입력 (Vercel AI Gateway)
    .venv/bin/streamlit run app.py                                   # 로컬 분석 앱 (기본 방식 C)
    .venv/bin/python run_experiments.py --variants A,B,C --draft     # 실험 (정답셋 검토 후에는 --draft 제거)
    .venv/bin/python -m scripts.export_web_data                      # 웹 페이지용 결과 내보내기
    .venv/bin/pytest -q                                              # 테스트 63개

환경변수: `AI_GATEWAY_API_KEY`, `LLM_BACKEND`(gateway 또는 ollama), `LLM_MODEL`, `DECISION_MODEL`, `DECISION_BASE_URL`, `JEV_BATCH`(20), `JEV_THRESHOLD`(0.5), `LLM_TIMEOUT`(60), `OLLAMA_URL`, `EMBED_MODEL`. 로컬 모델만 쓰려면 `LLM_BACKEND=ollama`, `LLM_MODEL=qwen3:1.7b`. OCR은 macOS 전용입니다.

`web/`은 저장된 실제 실행 결과를 보여 주는 정적 페이지(Vercel 배포용)이고 분석을 실행하지 않습니다. 분석 실행은 로컬 Streamlit 앱이 맡습니다.

## 검증 방법

- 단위 테스트 63개: 파싱·chunk, ZIP 안전, 근거 검증, 평가기(1:1 매칭, verified만 정답), 필터, LLM 어댑터. 가짜 HTTP는 테스트에서만 쓰고 결과로 보여 주지 않습니다.
- 정답셋 인용문이 원문 chunk에 그대로 있는지 테스트로 확인합니다.
- 실제 공고에 대한 end-to-end 실행(Streamlit 앱 포함), 두 계열 리뷰어(Python 리뷰어 + 다른 계열 리뷰어)의 코드 리뷰와 지적사항 수정(캐시 오류, 다운로드 검증, 평가 왜곡 등).

## 한계

- 공고 1건, 정답셋 draft(사람 검토 전). 모든 정확도는 잠정치입니다.
- Jev 미측정(위 설명). 필터 모델 선정도 정답 chunk 4개 기준이라 순위는 참고용입니다.
- 추출 LLM은 호스팅 모델이라 공고 본문이 외부(Vercel AI Gateway)로 전송됩니다. 공개 공고지만 민감한 문서에는 로컬 모델로 바꿔 쓰세요.
- 과제 지정 공고의 ZIP 안 견적서·사양서에는 직원 이름이 있어 웹 페이지에서는 제외했습니다.
- 검토한 대안: Docling, MinerU, Unstructured 같은 범용 문서 파서는 HWP 지원이 확인되지 않았고 의존성이 무거워 직접 구성했습니다.
- 모델이 한 문장에 나열된 서류를 하나로 합치는 경우가 있어 1:1 매칭 재현율이 0.72에 머뭅니다.

## 사용한 AI 도구

Claude Code(superpowers·ECC 스킬, 서브에이전트로 코드 리뷰와 웹 UI 작업), Vercel AI Gateway의 판단 모델과 LLM, 로컬 Ollama(qwen3, bge-m3). 정답셋 초안은 파이프라인 출력이 아니라 공고문 원문을 읽고 작성했고, 사람의 검토를 거쳐야 최종 수치가 됩니다.
