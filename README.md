# BidLens - AI 입찰공고 분석기

입찰공고 URL 하나를 넣으면 공고 페이지와 첨부파일(ZIP 안 파일 포함)을 자동으로 수집해서 **참여자격**, **제출서류**, **기타 조건**을 뽑고, 항목마다 **원문 인용과 위치**(파일, 쪽 또는 시트·셀)와 **검증 여부**를 보여 주는 도구입니다. 인용문이 원문에 실제로 있는지는 LLM이 아니라 Python이 검증합니다.

- 웹 화면(Vercel, `web/`): URL을 넣어 바로 분석하고 결과를 JSON/CSV로 내려받습니다. 저장된 실제 결과도 볼 수 있습니다.
- 로컬 앱(Streamlit, `app.py`): OCR(스캔 PDF·이미지·HWPX 안 그림)까지 포함한 전체 기능입니다.
- 평가: 공고별 정답셋과 비교해 정확도를 측정합니다(`run_experiments.py`).

## 한눈에 보는 결과

테스트 공고: 한국해양과학기술원 "10월 전산기기 공동구매_노트북, 모니터, 태블릿" (R26BK01834757), 정답 항목 24개.

| 방식 | 구성 | LLM에 넣은 chunk | 정밀도 | 재현율 | F1 | 필터+LLM 시간 | 비용(추정) |
|---|---|---|---|---|---|---|---|
| A | 전체 chunk -> LLM | 37 / 37 | 0.70 | 0.58 | 0.64 | 101.2초 | $0.0120 |
| B | BM25+벡터 검색 -> 판단 모델 -> LLM | 5 / 37 | 0.70 | 0.58 | 0.64 | 84.8초 | $0.0065 |
| **C (기본)** | **전체 chunk -> 판단 모델 -> LLM** | **7 / 37** | **0.70** | **0.58** | **0.64** | **50.5초** | **$0.0070** |

- 시간은 LLM 호출 시간(캐시에 기록된 값)과 필터 첫 실행 시간을 더해 구성한 값이며, 비용은 Vercel AI Gateway 공개 단가(2026-11-29 확인)로 토큰 수를 곱한 추정치입니다. 같은 구조의 공고 1건에서 한 번 잰 결과라 오차가 있습니다.
- 판단 모델이 정답이 들어 있는 chunk를 하나도 놓치지 않았고(후보 재현율 1.00) 정확도는 그대로인데, LLM에 보내는 양이 줄어 시간이 절반, 비용이 약 40% 줄었습니다. BM25+벡터(B)는 이 공고에서 정확도를 더 올리지 못했고 임베딩 약 38초가 더 들었습니다.
- 제출 시점 구분(입찰 제출 / 낙찰자만 / 계약 단계)의 정답 일치율 1.00, 필수·조건부 구분 일치율 0.86(짝지어진 항목 기준, 개수가 적어 참고용). 인용문 검증 통과율 0.80.
- 시간은 필터와 LLM 호출 시간의 합이며, 모든 방식에 같은 수집·파싱(OCR 포함 약 112초)은 뺐습니다. 비용은 토큰 수에 표시 단가를 곱한 추정치입니다(필터 비용은 게이트웨이 보고값).
- **주의**: 정답셋이 아직 사람의 최종 검토 전(draft)이고 공고 1건 기준입니다. 이 숫자로 다른 공고의 정확도를 판단할 수 없습니다. 평가기는 검토 전 정답셋으로는 `--draft` 없이 정확도를 내지 않습니다.

## 구조

    URL -> 수집(Adapter) -> 첨부 다운로드 -> ZIP 안전 해제 -> 파싱 -> 출처가 붙은 chunk
        -> 판단 모델로 관련 chunk 필터 -> LLM 구조화 추출 -> Python 근거 검증 -> 결과

**규칙(Python)**: 수집, 파일 형식 검증, ZIP 제한(깊이·개수·크기·경로 탈출), 파싱·chunk, 근거 검증, 평가 지표. **모델**: 어떤 문장이 자격·서류·기타 조건인지, 필수/조건부, 제출 시점과 주체, 인용문 선택.

| 파일 | 파싱 |
|---|---|
| 텍스트 PDF | PyMuPDF 직접 추출 (OCR 하지 않음) |
| 스캔 PDF | 텍스트 레이어가 거의 없고 페이지의 30% 이상을 이미지가 덮을 때만 PaddleOCR |
| XLSX / HWP | openpyxl / olefile 레코드 파서 |
| HWPX | XML 본문은 파싱, 안에 든 그림은 이미지별로 OCR해서 **별도 chunk**(원본 파일명 + 내부 이미지 경로 유지) |
| PNG, JPG | PaddleOCR |

**근거 검증**: 인용문이 인용한 chunk에 실제로 있고(공백 무시), 8글자 이상이며, 파일명이 수집한 파일일 때만 `verified`. 평가에서도 `verified` 예측만 정답으로 인정합니다.

## 사이트에 종속되지 않는 수집

- `src/collector/`: 사이트 전용 코드는 Adapter로만 분리했습니다. **Generic HTML Adapter**가 기본이고(표·정의 목록·`<span>라벨<b>값</b>`·글자 덩어리 등 라벨 옆 값 읽기, 첨부 링크는 확장자·`download` 속성·URL 힌트로 판별), BlueJodal 전용 처리는 `bluejodal.py` 하나뿐입니다. 새 사이트가 필요해도 문서 분석 코드는 바꾸지 않습니다.
- 일반 HTTP 수집을 먼저 하고, 내용이 비어 있거나 공고 정보를 못 찾는 JS 페이지에서만 Playwright(선택 의존성)를 씁니다. 첨부 링크가 없으면 공고 페이지 본문을 분석합니다.
- 실패는 단계와 유형으로 구분해서 사용자에게 보여 줍니다: 로그인 필요, 접근 제한(CAPTCHA), 404, 네트워크 오류, JS 렌더링 실패, 다운로드 실패(HTML 오류 페이지·형식 불일치), 지원하지 않는 형식, 확장자 불일치, OCR 사용 불가, 처리량·시간 상한. **접근 제한은 우회하지 않습니다.**
- `Content-Disposition` 파일명과 파일 내용(시그니처)으로 `download.do` 같은 이름의 첨부 형식을 판별하고, `utm_*` 같은 추적 파라미터는 요청 전에 제거합니다.

### 일반화 검증 (서로 다른 5개 사이트, 실제 URL)

| 사이트 | 결과 | 첨부 | chunk | 자격 / 서류 / 기타 (검증 통과 / 전체) | 시간 |
|---|---|---|---|---|---|
| touraz.kr | 성공 | 5개 (hwp 3, pdf 2) | 23 | 7 / 8 / 10 (21 / 25) | 26초 |
| g2bup.com | 성공 | 3개 (pdf 1, hwp 2) | 42 | 2 / 17 / 33 (43 / 52) | 180초 |
| krihs.re.kr | 성공 | 7개 (hwp 6, pdf 1) | 518 | 13 / 34 / 18 (43 / 65) | 653초 |
| ebid.kwater.or.kr | 부분 성공 | 링크를 찾지 못함 (동적 화면) | 4 (공고 본문) | 0 / 7 / 0 (3 / 7) | 13초 |
| centralbid.co.kr | 수집 중단 | 로그인 필요 (`fetch:login_required`) | - | - | - |

- 성공 3건은 첨부 파일까지 내려받아 분석한 결과입니다. 항목별 정답은 만들지 않았으므로 정확도가 아니라 "끝까지 동작했는가"만 봅니다.
- K-water 는 공고 메타데이터(제목·번호·마감일)만 읽었고 첨부 링크를 찾지 못해 공고 본문으로 대신 분석했습니다. 자격 요건은 0건이라 이 사이트는 지원한다고 말할 수 없습니다.
- centralbid 는 로그인 벽을 만나 중단하고 원인을 보고합니다. 로그인·CAPTCHA 는 우회하지 않습니다.
- krihs 는 chunk 가 518개라 시간이 오래 걸렸습니다(상한 설정을 크게 둔 점검용 실행입니다).

단일 공고에서 성공한 것을 모든 사이트에서 지원한다고 말할 수 없습니다. 위 표가 시험한 범위의 전부입니다.

## 분석 로직의 범용성 원칙

- **공통 스키마, 공고별 추출**: 참가 자격, 제출 서류(제출 시점 `bid_submission / awardee_only / contract_execution / unclear`, 제출 주체, 방법, 부수), 기타 조건, 원문 근거. 어떤 공고의 조건도 프롬프트·질의에 고정값으로 넣지 않으며, 공고 고유 단어가 프롬프트에 들어가지 못하게 막는 테스트가 있습니다.
- **명시되지 않은 값은 만들지 않음**: `not_found` / `unclear`로 표시하고, 조건부·낙찰자 전용·계약 단계 서류를 입찰자의 필수 제출서류와 구분합니다.
- **정답셋은 평가에서만**: `data/gold/`의 정답셋은 추출 로직이 읽지 않습니다. 정답셋은 공고번호별로 따로 두고(`find_gold`), 없는 공고는 추출만 하고 정확도는 내지 않습니다.
- **새 공고 평가 추가**: `data/gold/<공고번호>.json`을 같은 구조(`participation_requirements`, `submission_documents`, `contract_documents`, `other_conditions`, 항목마다 원문 인용)로 만든 뒤 `python run_experiments.py --urls <URL>`을 실행하면 됩니다.

## OCR: PaddleOCR 3.7.0 + PP-OCRv5 한국어

- 엔진: `paddleocr==3.7.0`, `paddlepaddle==3.0.0`, 검출 `PP-OCRv5_mobile_det`, 인식 `korean_PP-OCRv5_mobile_rec`을 명시적으로 지정했습니다. 공식 문서(v3.7.0)에서 `ocr_version`마다 지원 언어가 다르다고 하고 한국어 인식 모델이 PP-OCRv5 계열에 있어서 PP-OCRv6 기본값을 쓰지 않았습니다. CPU가 기본이고, GPU는 `OCR_DEVICE=gpu`이면서 실제로 지원될 때만 씁니다.
- 설치 환경(실제 확인): Python 3.12.13, macOS 26.7 Intel(x86_64). 이 플랫폼에서 pip가 제공하는 PaddlePaddle 3.x 휠이 3.0.0이라 그 버전으로 고정했고, 설치 후 초기화와 한국어 이미지 인식까지 실행해 확인했습니다. 첫 실행 때 모델 파일(약 20MB)을 내려받습니다.
- **We:Review(OCR-LLM) 재사용** — 영수증 전용 로직은 가져오지 않았습니다.

| We:Review 함수 | BidLens에서의 사용 | 바꾼 점 |
|---|---|---|
| `preprocess_for_ocr`, `safe_ocr` | `normalize_image` | 유니코드 경로·bytes·PIL(EXIF)·채널·dtype 정규화는 그대로. 실패 시 빈 128x128 이미지를 돌려주던 것을 예외로 변경(오류를 "텍스트 없음"으로 숨기지 않기 위해) |
| `extract_full_results_from_ocr` | `parse_predict` | PaddleOCR 3.x `predict()` 구조(`rec_texts`, `rec_scores`, `rec_boxes`)용 어댑터로 재작성. 영수증용 HEADER/FOOTER 영역 분류 제외 |
| `bbox_iou`, `dedupe_by_iou` | `bbox_iou`, `dedupe_lines` | 같은 페이지끼리, 신뢰도 높은 쪽 유지(그대로) |
| `compute_global_xy`, `ensure_global_coords` | `with_global_coords` | 페이지 번호를 반영한 문서 전체 좌표(그대로) |
| `sort_with_line_clustering`(DBSCAN) | `group_rows`, `row_text` | y 중심 줄 묶기와 여러 줄 박스 분리는 재사용. 1차원 DBSCAN(min_samples=1)은 간격 기준 분할과 같아 scikit-learn 없이 구현. **가로 간격이 큰 글상자는 `\|`로 칸을 구분**해 표의 열을 한 문장으로 합치지 않음 |

  가져오지 않은 것: 리뷰·쇼핑 노이즈 제거, 가격 기반 중복 제거, 상품명 두 줄 병합, 상품 이미지 탐지·마스킹, 긴 영수증 세로 타일링, 페이지 연결.
- **근거 보존**: OCR 결과는 줄 단위로 텍스트, 신뢰도, bbox, 페이지 번호, 원본 파일명, (HWPX면) 내부 이미지 경로를 `Chunk.ocr_lines`와 `Source`에 그대로 남깁니다.
- **실측한 것과 공식 수치의 구분**: 이 프로그램에서 직접 잰 값(`data/results/ocr_speed.json`, 1회 측정)은 스캔 PDF 1쪽(공고문 2쪽을 이미지로 만든 것) **약 25초**(CPU, Intel i7 6코어, 인식 배치 1)이고, 핵심 문구 10개를 모두 인식했습니다(평균 신뢰도 0.96). 인식 배치를 기본값으로 두면 같은 쪽이 약 45초였습니다. 공식 문서의 한국어 인식 모델 수치(평균 정확도 88.0%, CPU 추론 시간 표기)는 PaddleOCR 팀의 벤치마크이며 **우리가 측정한 값이 아닙니다**. 엔진 간 문자 오류율(CER) 비교는 하지 않았습니다.
- 한계: 다단 문서는 줄 단위로 읽어 열이 번갈아 나올 수 있습니다(좌표는 보존). 스캔 PDF는 파일당 10쪽까지만 OCR합니다(`MAX_OCR_PAGES`).

## 실험과 선택

**필터 모델**: Vercel AI Gateway의 무료 구간 판단 모델 13개를 같은 chunk 36개에 돌려 정답 chunk 4개를 얼마나 잘 찾는지 비교했습니다(`data/results/filter_model_bench.json`).

| 모델 | AUC | 재현율(임계값 0.5) | 남긴 chunk(36개 중) |
|---|---|---|---|
| **perplexity/pplx-decider-flash-v1.3** | 0.992 | **1.00** | 7 |
| microsoft/decision-1.1 | 0.992 | 0.75 | 4 |
| liquid/d1.2-ultra | 0.992 | 0.75 | 4 |
| liquid/d1.2 | 0.977 | 0.75 | 3 |
| baseten/joey-1 | 0.930 | 1.00 | 17 |

**추출 LLM**: 정답 chunk 4개에 같은 프롬프트로 6개 호스팅 모델을 비교해(`data/results/llm_bench_hosted*.json`) F1이 가장 높고 빠른 `qwen3-next-80b`를 선택했습니다.

| 모델 | 시간(4 chunk) | 정밀도 | 재현율 | F1 |
|---|---|---|---|---|
| **alibaba/qwen3-next-80b-a3b-instruct** | 20초 | 0.72 | 0.72 | **0.72** |
| alibaba/qwen3.7-flash | 247초 | 0.62 | 0.83 | 0.71 |
| google/gemini-2.5-flash-lite | 12초 | 0.50 | 0.78 | 0.61 |
| openai/gpt-5-nano | 203초 | 0.47 | 0.83 | 0.60 |
| openai/gpt-4.1-nano | 12초 | 0.47 | 0.44 | 0.46 |
| mistral/mistral-nemo | 35초 | 0.38 | 0.50 | 0.43 |

추론 과정을 길게 거치는 모델(`qwen3.7-flash`, `gpt-5-nano`)은 시간이 10배 이상 걸려 실사용 속도 기준에서 제외했습니다. 로컬 Ollama 모델은 CPU에서 느려 기본값으로 쓰지 않았고 `LLM_BACKEND=ollama`로만 선택할 수 있습니다. 필터 모델은 이 테스트 공고의 정답 chunk로 골랐기 때문에 다른 공고에서도 같다고 보장하지 않습니다.

### 판단 모델과 Jev의 관계
처음 구상은 Jev(TypeSafe)의 Noul 판단으로 chunk를 거르는 것이었습니다. Jev는 이 계정에서 유료 크레딧이 필요해(403) 쓰지 못했고, 같은 방식(Vercel 통합 Decisions API `/v1/decisions`)으로 쓰는 무료 구간 판단 모델로 같은 가설("판단 모델만으로 BM25·벡터 없이 관련 chunk를 거를 수 있는가")을 검증했습니다. `DECISION_MODEL=typesafe-ai/jev` 한 줄이면 Jev로 바꿀 수 있습니다. 판단 모델들의 정확도는 공개 벤치마크에서 몇 점 차이였지만([arXiv 2610.38448](https://arxiv.org/pdf/2610.38448), [Arize](https://arize.com/blog/decision-model-benchmark/), [DecideBench](https://github.com/choyiny/decidebench)) **Jev를 직접 측정한 것은 아닙니다.**

## 실행과 배포

    # 로컬(OCR·화면·테스트 포함)
    python3.12 -m venv .venv && .venv/bin/pip install -r requirements-local.txt
    cp .env.example .env                      # AI_GATEWAY_API_KEY 입력
    .venv/bin/streamlit run app.py            # 로컬 분석 앱(기본 방식 C)
    .venv/bin/python run_experiments.py --variants A,B,C --draft
    .venv/bin/pytest -q
    ANALYZE_ENABLED=1 .venv/bin/python -m scripts.dev_server 8000   # web/ + /api/analyze 를 로컬에서

- 의존성은 역할별로 나눴습니다: `requirements.txt`(핵심, Vercel 함수와 공용), `requirements-ocr.txt`(PaddleOCR 고정 버전), `requirements-app.txt`(Streamlit), `requirements-local.txt`(전부), `requirements-optional.txt`(Playwright).
- **Vercel 배포**: `web/`(정적)과 `api/analyze.py`(Python 함수, 최대 60초)가 함께 배포됩니다. 라이브 분석은 **기본값이 꺼짐**이라 Vercel 프로젝트 환경변수에 `ANALYZE_ENABLED=1`, `AI_GATEWAY_API_KEY`, `LLM_BACKEND=gateway`, `LLM_MODEL`, `DECISION_MODEL`을 넣어야 켜집니다(공개 주소가 크레딧을 쓰므로 접근 코드 `DEMO_CODE`가 없으면 기본적으로 닫혀 있고, 코드 없이 열려면 `ANALYZE_PUBLIC=1`을 따로 켜야 합니다). 서버리스에서는 OCR을 쓸 수 없어 스캔·이미지 파일은 파일명과 함께 "건너뜀"으로 표시하고, 처리량(chunk 25개)·시간(30초) 상한을 넘으면 일부 결과임을 알립니다. 내부망·로컬 주소와 리디렉션 경유 접근은 한 단계마다 검사해 차단하고, 응답 크기·첨부 개수·전체 시간·IP별 요청 횟수를 제한하며 요청마다 임시 폴더를 쓰고 지웁니다.
- **무료 구간 호출 제한**: 사용한 모델들은 분당 5회로 제한되어 있어(429 응답, `Retry-After` 준수) 큰 공고는 시간이 걸립니다. 라이브 분석은 chunk를 묶어 호출 수를 줄입니다.

## 검증

- 단위·통합 테스트 200개(`pytest`): 수집기(구조 3종, 로그인·CAPTCHA·SPA 분류), 파서·청킹, OCR 어댑터·읽기 순서, 스캔 판정, ZIP 안전, 근거 검증, 평가기(1:1 매칭, 검증된 예측만 정답), 필터·LLM 재시도(429), 서비스 입력 검증·상한, 범용성 가드. 가짜 HTTP·가짜 OCR은 테스트에서만 쓰고 결과로 보여 주지 않습니다.
- 정답셋 인용문이 원문에 그대로 있는지 테스트로 확인합니다.
- 서로 다른 계열의 에이전트 리뷰어로 코드 리뷰를 하고 지적사항을 수정했습니다. 실제 공고와 5개 외부 사이트로 end-to-end 실행했고(위 표), 웹 화면은 브라우저로 여러 해상도·라이트/다크에서 직접 확인했습니다(자동화 테스트로 남기지는 않았습니다).

## 한계

- 정답셋은 공고마다 따로 만드는 구조이고 지금 측정된 공고는 1건(정답 24개)입니다. 정답셋이 draft(사람 검토 전)라서 정확도는 잠정치입니다.
- 라이브 분석은 OCR이 없고 처리량·시간 상한이 있습니다. 첨부가 링크가 아닌 사이트(JS 버튼으로 내려받는 경우)는 공고 페이지 본문만 분석합니다.
- 호스팅 LLM에 공고 본문이 전송됩니다(공개 공고만 사용). 민감한 문서에는 로컬 모델(`LLM_BACKEND=ollama`)을 쓰세요.
- 모델이 한 문장에 나열된 서류를 하나로 합치거나 빠뜨리는 경우가 있어 재현율이 0.58에 머뭅니다.
- Docling, MinerU 같은 범용 문서 파서는 HWP 지원이 확인되지 않아 직접 구성했습니다.

## 사용한 AI 도구
Claude Code(superpowers·ECC 스킬, 서브에이전트로 코드 리뷰와 웹 UI 제작), Vercel AI Gateway의 판단 모델과 LLM, PaddleOCR. 정답셋 초안은 파이프라인 출력이 아니라 공고문 원문을 읽고 AI가 작성했으며, 독립 검토로 한 차례 고쳤습니다. 사람의 최종 확인 전이라 `draft` 상태이고, 확인 후에 `reviewed`로 바꿉니다.
