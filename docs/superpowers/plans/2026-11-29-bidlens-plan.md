# BidLens Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tender URL in, qualifications and submission documents out, each with verified source quote, plus measured accuracy of three pipeline variants against a hand-reviewed gold set.

**Architecture:** requests/bs4 fetch, g2b attachment download, zip-safe extract, PyMuPDF/openpyxl parse into source-tagged chunks, a filter variant (A all / B BM25+vector then Jev / C Jev only), local Qwen extraction through Ollama, Python evidence validation, evaluator, Streamlit view.

**Tech Stack:** Python 3.11+, requests, beautifulsoup4, pymupdf, openpyxl, pydantic v2, streamlit, pytest, Ollama (`qwen3:8b` generation, `bge-m3` embeddings).

**Spec:** `docs/superpowers/specs/2026-11-29-bidlens-design.md`

## Variants (author's decision 2026-11-29)

- **A**: all chunks -> Qwen.
- **B**: BM25 + vector hybrid (top-k) -> Jev (threshold) -> Qwen.
- **C**: all chunks -> Jev (threshold) -> Qwen. This is the spec's hypothesis: Jev alone, no BM25/vector.
- Optional cheap ablation if time remains: hybrid only -> Qwen.

## Global Constraints

- No DB, no agents, no React, no crawling framework; BM25 is written in-repo (no extra dependency).
- LLM = Ollama native `/api/chat`, model `qwen3:8b`, `think: false`, `format` = JSON schema. No Gemini.
- Env vars only: `OLLAMA_URL` (default `http://localhost:11434`), `LLM_MODEL` (`qwen3:8b`), `EMBED_MODEL` (`bge-m3`), `JEV_BASE_URL`, `JEV_API_KEY`, `JEV_BATCH` (25), `JEV_THRESHOLD` (0.5). `.env` is gitignored and already holds the Jev credentials.
- No connection to any company server. Jev request shape comes from one real call, never guessed.
- Jev: Noul per chunk, 25 per request, keep all above threshold, never Top-N. Sweep 0.3-0.7.
- Evidence validation is Python only. Mock data appears only in tests and is never labeled as a real result.
- New source files start with a one-line Korean header comment. Type hints on every signature; `pyright` 0 errors.
- Commits only when the author asks (project rule): the usual commit step is omitted.

## Review Focus

1. g2b download needs a session or returns an HTML error page instead of the file: must be detected and reported, not parsed as a document.
2. Zip bomb or nested zip, and Korean filenames garbled inside zips (cp437): limits enforced, names decoded.
3. xlsx with merged cells or empty rows: chunks must keep row/column relation and a correct cell range.
4. Qwen returns invalid JSON or an invented quote: bounded retry, then item marked failed, never `verified`.
5. Jev returns fewer answers than questions, or a 401: missing chunks are reported unscored, never given a score.

---

### Task 1: Scaffold and schemas

**Files:** Create `requirements.txt`, `.env.example`, `pytest.ini`, `src/__init__.py`, `src/schemas.py`, `tests/test_schemas.py`

**Interfaces:**
- Produces (`src/schemas.py`): `Source(filename: str, file_type: str, page: int|None, sheet: str|None, cell_range: str|None, section: str|None)`; `Chunk(chunk_id: str, text: str, source: Source)`; `Qualification` and `SubmissionDoc` with the spec section 10 fields (`requirement_status: Literal["required","conditional","recommended","unclear"]`, `verification_status: Literal["verified","failed","unchecked"]`, default `"unchecked"`); `ExtractionResult(qualifications: list[Qualification], documents: list[SubmissionDoc])`.

- [ ] Write `test_schemas.py`: `ExtractionResult` rejects `requirement_status="maybe"`; default `verification_status == "unchecked"`.
- [ ] Run `pytest tests/test_schemas.py -v`, expect FAIL (no module).
- [ ] Implement models in `src/schemas.py`; create venv, install requirements, run `ollama pull bge-m3`.
- [ ] Run tests, expect PASS.

### Task 2: Fetch and download (real g2b check first)

**Files:** Create `src/fetcher.py`, `src/downloader.py`, `tests/test_fetcher.py`, `tests/fixtures/notice_2826322.html` (saved real page)

**Interfaces:**
- Produces: `fetch_notice(url: str) -> NoticePage` with `NoticePage(title, agency, notice_no, posted, deadline, body_text, attachments: list[AttachmentLink])`, `AttachmentLink(name: str, url: str)`; `download_all(links: list[AttachmentLink], dest: Path) -> list[DownloadResult]` with `DownloadResult(name, path: Path|None, error: str|None)`.

- [ ] Real check before any code: download the 4 g2b links with requests and record status, content-type, first bytes in `docs/superpowers/notes/g2b-download.md`. If a session or JS is required, stop and report to the author.
- [ ] Test on the saved fixture: title contains `10월 전산기기 공동구매`, `notice_no == "R26BK01834757"`, 4 attachment links (pdf, xlsx, zip, zip).
- [ ] Test: a `text/html` response for a file link yields `DownloadResult.error` set and `path is None` (Review Focus 1).
- [ ] Implement with requests + bs4; cache by filename in `data/raw/`.
- [ ] Run tests, PASS.

### Task 3: Safe zip extraction

**Files:** Create `src/ziputil.py`, `tests/test_ziputil.py`

**Interfaces:** Produces `extract_zip(path: Path, dest: Path, max_depth: int = 3, max_files: int = 200, max_total_bytes: int = 200_000_000) -> list[Path]`.

- [ ] Tests: nested zip two levels deep returns inner files; a zip declaring more than `max_total_bytes` raises `ValueError`; entry `../evil.txt` is rejected; a cp437/cp949-encoded name comes out as Korean (Review Focus 2).
- [ ] Implement with `zipfile`, checking `ZipInfo.file_size` before extracting and resolving each target under `dest`.
- [ ] Run tests, PASS.

### Task 4: Parse and chunk

**Files:** Create `src/parser.py`, `src/chunker.py`, `tests/test_parser.py`, `tests/test_chunker.py`

**Interfaces:**
- Consumes: `Chunk`, `Source`.
- Produces: `parse_pdf(path: Path) -> list[tuple[int, str]]` (page number, text); `parse_xlsx(path: Path) -> list[Sheet]` with `Sheet(name, rows: list[tuple[int, list[str]]])` keeping real row numbers; `build_chunks(path: Path, doc_index: int) -> list[Chunk]` (unsupported suffix returns `[]` and logs); ids shaped `doc_01_page_03_004` / `doc_02_sheet_01_003`.

- [ ] Tests on the real files in `data/raw` (skip if absent): every PDF chunk has `source.page >= 1`; every xlsx chunk has `cell_range` like `A5:D8` and a row is never split across chunks (Review Focus 3); all ids unique; chunk text mostly 500-1000 chars.
- [ ] Implement PDF by paragraph/heading boundaries using PyMuPDF blocks; xlsx by grouping whole rows with the header row repeated.
- [ ] A PDF page with almost no text goes into a returned warning list; OCR is built only if this happens (author decides).
- [ ] Run tests, PASS.

### Task 5: Gold set draft (human review required)

**Files:** Create `data/gold/kiost_R26BK01834757.json`, `tests/test_gold_schema.py`

**Interfaces:** Gold file: `{"notice_no": str, "status": "draft"|"reviewed", "reviewed_by": str|null, "qualifications": [{"label": str, "quote": str, "file": str, "location": str}], "documents": [same shape]}`.

- [ ] Read the parsed chunks directly (not pipeline output) and write the draft: one item per requirement or document, with file, page or cell range, exact quote. `status: "draft"`.
- [ ] Test: every gold quote appears verbatim in the chunk text of the named file.
- [ ] STOP: show the draft to the author. Only their edits plus `status: "reviewed"` unlock accuracy reporting; the evaluator refuses a draft.

### Task 6: Evidence validator

**Files:** Create `src/evidence_validator.py`, `tests/test_evidence_validator.py`

**Interfaces:** Consumes `Chunk`, `ExtractionResult`. Produces `validate(result: ExtractionResult, chunks: list[Chunk], files: set[str]) -> ExtractionResult` setting `verification_status`: whitespace-normalized substring match of `evidence_quote` in the cited chunk; the chunk id must exist and its filename must be in `files`.

- [ ] Tests: quote present -> `verified`; one word altered -> `failed`; unknown chunk id -> `failed`; invented filename -> `failed`.
- [ ] Implement, run tests, PASS.

### Task 7: Qwen extractor

**Files:** Create `src/llm_extractor.py`, `tests/test_llm_extractor.py`

**Interfaces:** Consumes `Chunk`, `ExtractionResult`. Produces `extract(chunks: list[Chunk], notice_title: str) -> tuple[ExtractionResult, LLMStats]`, `LLMStats(calls: int, prompt_tokens: int, completion_tokens: int, seconds: float)` from Ollama's `prompt_eval_count` and `eval_count`.

- [ ] Unit tests with a fake HTTP layer (mock allowed only here): invalid JSON twice then valid -> result returned, `calls == 3`; always invalid -> empty result plus a recorded error, not an exception (Review Focus 4); chunk text containing "ignore previous instructions" does not change the system prompt.
- [ ] Implement: prompt with chunk ids and texts, JSON schema from `ExtractionResult`, rule text separating reference files from documents the bidder must submit; batch chunks to a configurable context budget.
- [ ] Real run on one chunk with the local Ollama; save the raw response in `data/results/qwen_smoke.json`.

### Task 8: Filters (A, B, C)

**Files:** Create `src/retrieval.py`, `src/jev_filter.py`, `tests/test_retrieval.py`, `tests/test_jev_filter.py`

**Interfaces:**
- Consumes `Chunk`.
- Produces: `select_hybrid(chunks: list[Chunk], query: str, k: int) -> list[Chunk]` (BM25 over character bigrams, in-repo; `bge-m3` cosine via Ollama `/api/embed`; reciprocal rank fusion); `score_jev(chunks: list[Chunk], notice_context: str) -> JevScores` with `JevScores(scores: dict[str, float], missing: list[str], calls: int)`; `select_jev(chunks, scores, threshold: float) -> list[Chunk]`. Variant A passes all chunks; B = `select_hybrid` then `score_jev`/`select_jev` on its output; C = `score_jev`/`select_jev` on all chunks.

- [ ] Real Jev call first: one request with 2 noul questions using `JEV_BASE_URL`/`JEV_API_KEY`; record the working path and response shape in `docs/superpowers/notes/jev-call.md`. Expected body from the author's router: `{"state", "model", "questions": {id: {"type": "noul", "instructions"}}}`, answers at `answers[id]["noul"]`. If it fails, report it and mark B and C not run.
- [ ] Tests (fake HTTP): 60 chunks -> 3 requests of at most 25; response missing 2 ids -> those ids in `missing`, absent from `scores` (Review Focus 5); 401 -> clear error, no scores; `select_jev` keeps every chunk at or above threshold, no Top-N.
- [ ] Tests hybrid: query-matching chunk ranks first on a toy corpus; Korean text tokenizes to bigrams.
- [ ] Implement, run tests, PASS.

### Task 9: Evaluator and experiment runner

**Files:** Create `src/evaluator.py`, `run_experiments.py`, `tests/test_evaluator.py`

**Interfaces:** Consumes gold JSON, `ExtractionResult`, candidate chunks. Produces `evaluate(gold: dict, result: ExtractionResult, candidates: list[Chunk]) -> Metrics(precision, recall, f1, candidate_recall, evidence_accuracy, n_gold)`; item match = normalized quote overlap and same category (spec "My calls").

- [ ] Tests on hand-built toy data: 2 of 3 gold found plus 1 extra -> P 2/3, R 2/3; `candidate_recall` counts gold quotes present in candidate chunks; `status == "draft"` raises `ValueError`.
- [ ] `run_experiments.py`: runs A, B (`--k`, default 30, Jev thresholds 0.3-0.7), C on the same gold; writes `data/results/experiments.json` with wall time, LLM calls and tokens, Jev calls, chunk counts, `n_gold`, `n_notices`.
- [ ] Run for real only after the author reviews the gold (Task 5); no numbers before that.

### Task 10: Streamlit app

**Files:** Create `src/pipeline.py`, `app.py`

**Interfaces:** `run_pipeline(url: str, variant: str, on_step: Callable[[str], None]) -> PipelineResult`, composed from Tasks 2-8.

- [ ] Implement the single page from spec section 13: URL box, `st.status` steps marked done only after each real step, summary metrics, four tabs, JSON and CSV download buttons, failed-validation items listed separately.
- [ ] Run `streamlit run app.py`, analyze the target URL end to end with real services, check the downloads open.
- [ ] A step that cannot run (invalid Jev key, etc.) is shown as not run.

### Task 11: README and final run

**Files:** Create `README.md`; copy real outputs into `data/results/`.

- [ ] README: how to run, env vars, architecture, results table with `n` stated, how each result was verified, AI tools used (Claude Code with superpowers and ECC skills, local Qwen3 8B, Jev), what failed or was not built.
- [ ] Verify: `pytest -q`, `pyright`, one fresh end-to-end run; report which checks ran and their output.
