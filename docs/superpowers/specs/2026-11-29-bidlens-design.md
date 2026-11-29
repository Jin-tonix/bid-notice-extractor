# BidLens design (2026-11-29)

## Intent and why
Job-application assignment (Electeriors AI Problem Solver), due Tue 2026-12-01 18:00 KST. Input: a tender notice and its attachments. Output: participation qualifications and submission documents, each with source quote and location. The assignment grades: where rules vs LLM split, hand-made gold set with accuracy numbers, cost/time per notice, how results were verified, which AI tools were used. The author must be able to explain every line in an interview.

Target notice: KIOST "10월 전산기기 공동구매_노트북, 모니터, 태블릿", R26BK01834757, page https://bluejodal.kr/notices/2826322 (title and number verified to match on 2026-11-29).

## Goals
- URL in, JSON/CSV and Streamlit view out, with per-item evidence (file, page or sheet/cell, quote, verified flag).
- Python (not LLM) verifies every quote against chunk text.
- Gold set written by hand; Precision/Recall/F1, Candidate Recall, Evidence Accuracy reported with sample size stated.
- Per-notice wall time and call count recorded; tokens recorded if the local server reports them. API cost is 0 (local model); stated as such, not hidden.

## Non-goals
DB, vector DB, BM25 by default, agents, React, crawling frameworks, OCR unless a scanned page actually exists.

## Anti-goals (failure even if it runs)
- Claiming accuracy from one notice without stating n.
- Treating a reference file as a submission document.
- Mock output shown as real result.
- Gold set derived from model output.

## Constraints
- 4-hour scope. Minimal dependencies: requests, bs4, PyMuPDF, openpyxl, zipfile, pydantic, streamlit, an OpenAI-compatible HTTP client for the local server.
- Extraction model is a local Qwen (author's decision 2026-11-29), replacing Gemini. Small local models break JSON more often: use schema-constrained output where the server supports it, plus Pydantic validation and bounded retry.
- Zip limits: depth, total size, file count.
- No keys in code; `.env` gitignored.
- Original Jev router repo and OCR-LLM repo are NOT on this machine; Jev request format must not be guessed.

## Approaches considered
1. **Spec as written**: all chunks -> Jev (Noul) -> LLM. Strong personal-tech story; blocked if Jev access is missing, and a reviewer cannot reproduce it.
2. **Compare three filters (recommended)**: A all chunks -> Qwen; B BM25 + vector hybrid retrieval (author's decision 2026-11-29; embeddings from a local Ollama model such as bge-m3, scores merged by reciprocal rank fusion, top-k) -> Qwen, i.e. the conventional RAG baseline that Jev is compared against; C Jev -> Qwen. Author's update 2026-11-29: B is BM25 + vector -> Jev -> Qwen; C is all chunks -> Jev -> Qwen (Jev alone, the spec's hypothesis); A unchanged. Same gold set. Answers "where to split rules vs LLM" with numbers; C is a pluggable adapter, so missing Jev access degrades to A vs B instead of failure. With a local model, filtering also matters for speed and context length, which gives B/C a measurable benefit.
3. **LLM only**: simplest, but no split to discuss.

Chosen by the author's request: approach 1 pipeline; my proposal: approach 2 (pending the author's confirmation).

## Decisions (author)
- Use the written spec as base. ECC skills and agent teams are allowed.
- Local Qwen instead of Gemini.

## My calls (author may override)
- Experiments A / B / C as above; Jev threshold swept over 0.3-0.7, no Top-N cut.
- Build order: fetch/download/zip -> parse/chunk -> gold template -> Qwen extraction + validator -> evaluator -> filters B and C -> Streamlit last.
- Add 2-3 similar KIOST notices to the gold set if time allows, to avoid n=1.
- Chunk size 500-1000 chars, table rows kept whole.
- Talk to the local model through an OpenAI-compatible endpoint (base URL and model name from env), so Ollama / LM Studio / mlx-lm all work.
- Parsing tests use mock; real-run results are labeled by source.
- Matching rule (builder-check answer): one item = one requirement a bidder must satisfy or one document a bidder must hand in; a requirement split across sentences is one item if it has one quote span. Gold item matches a predicted item when the evidence quotes overlap (normalized text) and the category (qualification vs document) agrees; label wording is not compared. Reference-file vs submission-document is decided by the model with the prompt rule, then audited in the gold set.
- Attachments (checked on the saved page 2026-11-29): 4 links on g2b.go.kr, no HWP: 견적요청 공고문 .pdf, 물품내역서 .xlsx, 견적서 .zip, 제품사양서 .zip. Downloads come from g2b; whether they need a session is checked in build step 1. Fetched files are cached under data/raw so tests and the demo run offline.
- Ollama: use its native `/api/chat` with `format` = JSON schema and `think: false`; it returns token counts. Variant A (all chunks) runs only if time per notice stays reasonable; otherwise it is run on a subset and labeled so.
- Minimum deliverable accepts n=1 with the caveat stated; extra notices only if time remains. README lists AI tools used and how each result was verified; a saved real run ships in data/results for graders without Ollama.

## Open items (need the author)
- Qwen runtime found on this Mac: Ollama with `qwen3:8b` (8.2B, pulled 2026-11-29). Qwen3 has a thinking mode; disable it for extraction (speed, clean JSON). Confirm this is the model to use.
- Jev: the author's personal TypeSafe account (author's statement 2026-11-29), so it may be used here. Credentials were copied once into the gitignored local `.env` as `JEV_API_KEY` / `JEV_BASE_URL`; the project has no runtime link to any company server. If a call fails, experiment C is reported as not run and A vs B stands. Request shape is verified by one real call as the first build step; no guessing.

## Left to the builder
File layout (spec section 14, `gemini_extractor.py` becomes `llm_extractor.py`), schemas (spec section 10), Streamlit layout (spec section 13), error handling (spec section 15).
