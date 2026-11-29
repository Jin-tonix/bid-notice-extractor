# BidLens - AI tender notice analyzer

Input: a tender notice URL. Output: participation qualifications and submission documents, each with the original quote and its location (file, page or sheet/cell), checked by Python.

Target notice (assignment): KIOST "10월 전산기기 공동구매_노트북, 모니터, 태블릿", R26BK01834757, https://bluejodal.kr/notices/2826322 (title and number checked to match).

## Run

    python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
    ollama pull qwen3:1.7b && ollama pull bge-m3
    cp .env.example .env            # add JEV_BASE_URL / JEV_API_KEY only if you have paid Jev access
    .venv/bin/streamlit run app.py
    .venv/bin/python run_experiments.py --variants A,H --draft   # experiments (needs reviewed gold without --draft)
    .venv/bin/pytest -q

Env vars: `OLLAMA_URL`, `LLM_MODEL` (qwen3:1.7b), `EMBED_MODEL` (bge-m3), `JEV_BASE_URL`, `JEV_API_KEY`, `JEV_BATCH` (25), `JEV_THRESHOLD` (0.5). OCR uses Apple Vision (macOS only).

## Pipeline and where rules end and the LLM begins

URL -> fetch (requests, bs4) -> download 4 attachments -> safe zip extraction -> parse (PDF PyMuPDF, XLSX openpyxl, HWP via olefile, HWPX XML, PNG and scanned pages via OCR) -> chunks with source -> filter -> Qwen extraction -> Python evidence validation -> Streamlit.

- Rules (Python): fetching, zip limits (depth, count, size, path traversal), parsing, chunking, quote/chunk/file validation, metrics.
- LLM (local Qwen3 via Ollama, JSON-schema output): deciding what is a qualification or a bidder-submitted document, status, and the quote. The prompt separates buyer-supplied reference files from documents the bidder must submit.
- The LLM never decides whether evidence is valid: an item is `verified` only if its quote is found (whitespace-normalized) in the cited chunk and the file name is a collected file.
- Filters compared: A all chunks -> Qwen; H BM25 (char bigrams, in-repo) + bge-m3 vectors (RRF, top 12) -> Qwen; B H then Jev noul -> Qwen; C all -> Jev noul -> Qwen.

## Results (read the caveats)

Gold set: `data/gold/kiost_R26BK01834757.json`, 18 items, 1 notice (n=1). **Its status is `draft`: AI-drafted from the notice text, not yet human-reviewed**, so the numbers below are provisional and the evaluator refuses to report accuracy for a draft unless `--draft` is passed.

| Variant | LLM input chunks | LLM time | Precision | Recall | F1 | Candidate recall |
|---|---|---|---|---|---|---|
| A all -> Qwen | 36 / 36 | 409 s | 0.16 | 0.50 | 0.24 | 1.00 |
| H BM25+vector -> Qwen | 12 / 36 | 177 s | 0.33 | 0.50 | 0.40 | 1.00 |
| B, C (Jev) | not run | - | - | - | - | - |

Jev was not run: the gateway key answers 403 "Free tier users do not have access to this model" for all Jev models; it needs paid AI Gateway credit (listed price 0.042 USD per 1M input tokens, output free). The adapter (`src/jev_filter.py`) is tested with a fake HTTP layer only; no real Jev score exists, and none was invented.

Cost: local model, API cost 0. Time per notice: parsing about 70 s (OCR of 5 images), Qwen3 1.7B about 11 s per chunk on this Intel CPU. Extraction results are cached per chunk, so variants share one Qwen pass; the reported LLM time of a variant is the sum of its chunks' recorded generation times.

Model choice (one chunk, same prompt): qwen3:8b 233 s, qwen3:4b 170 s (8/8 quotes verified), qwen3:1.7b 58 s (6/7 verified). 1.7B was chosen for speed; its quotes fail verification more often, and failures are shown, not hidden.

## How results were verified

- Unit tests (40) for parsing, zip safety, validator, evaluator, filters (fake HTTP only in tests, never shown as results).
- Gold quotes are checked to exist verbatim in the source text; matching is one-to-one so one prediction cannot score twice.
- Headless run of the Streamlit app against the live notice, with the 4 tabs, tables and JSON/CSV downloads.

## Limitations

- n=1 notice; gold not yet human-reviewed; Jev experiments not run.
- Low precision for A comes from the model extracting "requirements" from vendor quotes and spec sheets in the zip files; this is exactly what filtering should remove.
- The model often merges several documents listed in one sentence into one item, which a one-to-one matcher counts as misses.

## AI tools used

Claude Code (with superpowers and ECC skills; two independent reviewers at the end), local Qwen3 (1.7B, 4B, 8B tried) and bge-m3 through Ollama. The gold draft was written by reading the notice text, not from pipeline output, and must be reviewed by a person before the numbers are final.
