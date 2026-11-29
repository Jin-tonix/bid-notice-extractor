# BidLens - AI 입찰공고 분석기

입찰공고 URL을 넣으면 공고 페이지와 첨부파일(ZIP 안 파일 포함)을 자동으로 수집해서 **참여자격**과 **제출서류**를 뽑고, 항목마다 **원문 인용과 위치**(파일, 쪽 또는 시트·셀)를 보여 주는 도구입니다. 인용문이 원문에 실제로 있는지는 LLM이 아니라 Python이 검증합니다.

- 대상 공고: 한국해양과학기술원 "10월 전산기기 공동구매_노트북, 모니터, 태블릿" (R26BK01834757)
- 입력: 공고 URL / 출력: 참여자격 목록, 제출서류 목록, 항목별 원문 근거와 검증 상태
- 첨부 20개 파일(PDF, XLSX, HWP, HWPX, PNG)을 모두 읽습니다.

## 한눈에 보는 결과

| 방식 | 구성 | 정밀도 | 재현율 | F1 | 총 시간 | 비용(추정) |
|---|---|---|---|---|---|---|
| A | 전체 chunk -> LLM | 0.57 | 0.72 | 0.63 | 71.7초 | $0.0067 |
| B | BM25+벡터 검색 -> 판단 모델 -> LLM | 0.59 | 0.72 | 0.65 | 86.0초 | $0.0046 |
| **C (선택)** | **전체 chunk -> 판단 모델 -> LLM** | **0.59** | **0.72** | **0.65** | **40.8초** | **$0.0047** |

공고 1건 기준, 정답 항목 18개. 시간은 수집, 파싱(OCR 포함), 필터, LLM의 합계이고 비용은 토큰 수에 표시 단가를 곱한 추정치입니다.

**결론**: 판단 모델 하나로 관련 chunk를 먼저 거르면(C) 정확도는 그대로이면서 시간이 43%, 비용이 약 30% 줄었고, 정답이 들어 있는 chunk를 하나도 놓치지 않았습니다(후보 재현율 1.00). 문서가 작은 이 공고에서는 BM25+벡터 검색(B)이 정확도를 더 올리지 못했고 임베딩 때문에 오히려 느렸습니다.

## 어떻게 만들었나

    URL -> 수집 -> 첨부 다운로드 -> ZIP 안전 해제 -> 파싱 -> chunk(출처 보존)
        -> 판단 모델로 관련 chunk 필터 -> LLM으로 구조화 추출 -> Python 근거 검증 -> 결과 화면

**규칙(Python)이 맡은 일**: 수집과 다운로드, 파일 형식 검증, ZIP 해제(깊이, 파일 수, 총 크기, 경로 탈출 제한), 파싱과 chunk, 근거 검증, 평가 지표 계산.
**모델이 맡은 일**: 어떤 문장이 참여자격이고 제출서류인지 판단, 필수/조건부 구분, 인용문 선택. 발주기관이 준 참고 파일(제품사양서, 물품내역서)과 입찰자가 내야 할 서류를 구분하도록 지시했고, 문서 안의 지시문은 신뢰하지 않는 데이터로 취급합니다.

| 파일 형식 | 파싱 방법 |
|---|---|
| PDF | PyMuPDF (텍스트 없는 스캔 페이지만 OCR) |
| XLSX | openpyxl (행 번호 유지, 헤더 반복 chunk) |
| HWP / HWPX | olefile 레코드 파서 / XML 파서 (HWPX 안 그림은 OCR) |
| PNG, 이미지 | Apple Vision OCR (한국어) |

**근거 검증 규칙**: 인용문이 인용한 chunk에 실제로 있고(공백 무시), 8글자 이상이며, 파일명이 수집한 파일일 때만 `verified`입니다. 평가에서도 `verified`인 예측만 정답으로 인정합니다.

## 실험과 선택

### 1. 필터 모델: 어떤 판단 모델이 좋은가
판단 모델(decision model)은 "이 chunk에 자격 조건이나 제출서류가 있는가?"에 대해 예/아니오 확률만 짧게 답하는 모델입니다. Vercel AI Gateway의 무료 구간 판단 모델 13개를 같은 chunk 36개에 돌려, 정답이 들어 있는 chunk 4개를 얼마나 잘 찾는지 비교했습니다 (`data/results/filter_model_bench.json`).

| 모델 | AUC | 재현율(임계값 0.5) | 남긴 chunk(36개 중) |
|---|---|---|---|
| **perplexity/pplx-decider-flash-v1.3** | 0.992 | **1.00** | 7 |
| microsoft/decision-1.1 | 0.992 | 0.75 | 4 |
| liquid/d1.2-ultra | 0.992 | 0.75 | 4 |
| liquid/d1.2 | 0.977 | 0.75 | 3 |
| baseten/joey-1 | 0.930 | 1.00 | 17 |

정답 chunk를 놓치지 않으면서 가장 적게 남긴 `pplx-decider-flash-v1.3`를 선택했습니다.

### 2. 추출 LLM: 어떤 모델이 정확하고 빠른가
정답 chunk 4개에 같은 프롬프트로 6개 호스팅 모델을 비교했습니다 (`data/results/llm_bench_hosted*.json`).

| 모델 | 시간(4 chunk) | 정밀도 | 재현율 | F1 |
|---|---|---|---|---|
| **alibaba/qwen3-next-80b-a3b-instruct** | 20초 | 0.72 | 0.72 | **0.72** |
| alibaba/qwen3.7-flash | 247초 | 0.62 | 0.83 | 0.71 |
| google/gemini-2.5-flash-lite | 12초 | 0.50 | 0.78 | 0.61 |
| openai/gpt-5-nano | 203초 | 0.47 | 0.83 | 0.60 |
| openai/gpt-4.1-nano | 12초 | 0.47 | 0.44 | 0.46 |
| mistral/mistral-nemo | 35초 | 0.38 | 0.50 | 0.43 |

F1이 가장 높고 빠른 `qwen3-next-80b`를 선택했습니다. 추론형 모델(qwen3.7-flash, gpt-5-nano)은 재현율은 높지만 생각하는 데 시간이 많이 걸려 실용적이지 않았습니다. 로컬 Qwen3 1.7B(Ollama)도 시험했는데 CPU에서 chunk당 약 1분, 재현율 0.39였습니다. 로컬 실행은 `LLM_BACKEND=ollama`로 쓸 수 있습니다.

### 3. 파이프라인 구성: 필터를 어디까지 쓸까 (A / B / C)
맨 위 결과표가 이 실험입니다. 같은 정답셋과 같은 추출 결과를 공유해서 필터만 바꿔 비교했고, 판단 모델 임계값은 0.3~0.7을 모두 돌렸습니다(`data/results/experiments.json`). 0.5 이상에서 결과가 안정적이어서 0.5를 기본값으로 썼습니다.

## 판단 모델과 Jev의 관계
처음 구상은 Jev(TypeSafe)의 Noul 판단으로 chunk를 거르는 것이었습니다. Jev는 이 계정에서 유료 크레딧이 필요해서 호출할 수 없었고, 같은 방식으로 쓸 수 있는 무료 구간 판단 모델로 같은 가설("판단 모델만으로 BM25·벡터 없이 관련 chunk를 거를 수 있는가")을 검증했습니다. 요청 형식이 Vercel 통합 Decisions API(`/v1/decisions`)로 같아서 `DECISION_MODEL=typesafe-ai/jev` 한 줄이면 Jev로 바꿀 수 있습니다.
판단 모델들의 정확도는 공개 벤치마크에서 몇 점 차이였지만([arXiv 2610.38448](https://arxiv.org/pdf/2610.38448), [Arize](https://arize.com/blog/decision-model-benchmark/), [DecideBench](https://github.com/choyiny/decidebench)), **Jev를 직접 측정한 것은 아닙니다.**

## 검증
- 단위 테스트 63개: 파싱과 chunk, ZIP 안전성, 근거 검증, 평가기(1:1 매칭, 검증된 예측만 정답 인정), 필터, LLM 어댑터. 가짜 HTTP는 테스트에서만 쓰고 결과로 보여 주지 않습니다.
- 정답셋의 인용문이 원문에 그대로 있는지 테스트로 확인하고, 평가기는 정답셋이 사람 검토 전이면 `--draft` 없이는 정확도를 내지 않습니다.
- 실제 공고로 end-to-end 실행하고, 서로 다른 두 계열의 리뷰어로 코드 리뷰를 받아 지적사항을 수정했습니다.
- `web/`: 저장된 실제 결과를 보여 주는 정적 페이지(분석을 실행하지 않음). ZIP 안 견적서에는 개인 이름이 있어 공고문 PDF에서 나온 항목만 공개합니다.

## 한계
- 공고 1건, 정답 18개 기준입니다. 일반화하려면 공고를 더 늘려야 합니다.
- **정답셋은 공고문 원문을 읽고 만든 초안이며 사람의 최종 검토 전**입니다(`data/gold/REVIEW.md`). 그래서 위 정확도는 잠정치입니다.
- 모델이 한 문장에 나열된 서류를 하나로 합치는 경우가 있어 재현율이 0.72에 머뭅니다.
- 추출 LLM은 호스팅 모델이라 공고 본문이 외부로 전송됩니다. 공개 공고지만 민감한 문서에는 로컬 모델을 쓰세요.
- chunk가 수천 개로 늘어 판단 모델 호출이 많아지면, 앞단에서 BM25+벡터로 좁히는 B 방식이 다시 유리할 수 있습니다(이번 공고에서는 불필요했음).
- OCR은 macOS 전용(Apple Vision)입니다. Docling, MinerU 같은 범용 문서 파서는 HWP 지원이 확인되지 않아 직접 구성했습니다.

## 실행

    python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
    cp .env.example .env                      # AI_GATEWAY_API_KEY 입력
    .venv/bin/streamlit run app.py            # 분석 앱 (기본 방식 C)
    .venv/bin/python run_experiments.py --variants A,B,C --draft
    .venv/bin/pytest -q

주요 환경변수: `AI_GATEWAY_API_KEY`, `LLM_BACKEND`(gateway/ollama), `LLM_MODEL`, `DECISION_MODEL`, `JEV_THRESHOLD`(0.5).

## 사용한 AI 도구
Claude Code(superpowers, ECC 스킬, 서브에이전트로 코드 리뷰와 웹 UI 제작), Vercel AI Gateway의 판단 모델과 LLM, 로컬 Ollama. 정답셋 초안은 파이프라인 출력이 아니라 공고문 원문을 직접 읽고 작성했습니다.
