# ScanLingo — German Official Correspondence OCR & Triage

ScanLingo processes skewed phone photos and digital PDFs of German official letters (*Finanzamt Mahnung*, *Anhörung im Bußgeldverfahren*, vehicle insurance warnings) into verified English translations, plain-English summaries, deadlines, action points, risk notices, cleaned German documents, and exact-format DOCX/PDF reports.

**Core Architecture Rule:** Deterministic Python extractors (`app/services/extractors/`) are the **source of truth** for IBANs, dates, currency amounts, case IDs, plates, and legal citations. The local LLM handles translation, narrative summary, and term explanation only.

---

## Run Fully Local (Zero Cloud API Key Required)

### 1. Pull Local Ollama Models
```powershell
ollama serve
ollama pull qwen2.5:7b-instruct
# Optional fast 3B fallback (~1.9 GB):
ollama pull qwen2.5:3b
```

### 2. Install Backend & Isolated PaddleOCR Worker
FastAPI runs in `backend/.venv` and invokes native **PaddleOCR (PP-OCRv5)** inside an isolated Python 3.12 process (`backend/.venv312`) so OCR memory is released before Qwen loads.
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# Separate Python 3.12 environment for PaddlePaddle + PaddleOCR
py -3.12 -m venv .venv312
.\.venv312\Scripts\pip.exe install paddlepaddle paddleocr

copy .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. Start Frontend Web App
```powershell
cd frontend
npm install
npx next dev -p 3000
```
Open **http://localhost:3000** (API docs: **http://127.0.0.1:8000/docs**).

### 4. Run Golden Regression, Corpus Label/Eval Gates & CLI
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v --tb=short
.\.venv\Scripts\python.exe -m scanlingo eval --set regression --mode local_only
.\.venv\Scripts\python.exe -m scanlingo eval --set synthetic --count 520
.\.venv\Scripts\python.exe -m scanlingo eval --mode hybrid --split dev
.\.venv\Scripts\python.exe -m scanlingo eval --mode hybrid --split test
.\.venv\Scripts\python.exe ..\scripts\measure_accuracy.py

# Pre-fill draft ground-truth YAML for manual review (leaves reviewed=false until confirmed):
.\.venv\Scripts\python.exe -m scanlingo label ..\tests\corpus\images\Image (46).jpg --interactive

# Scaffold a new German document type without touching Python logic:
.\.venv\Scripts\python.exe -m scanlingo new-type resident_parking_permit --label "Bewohnerparkausweis"
```

---

## Hybrid / Cloud Privacy Model, Zero-Retention & Cost Caps
- **Local-First Default (`LLM_MODE=local_only` / `hybrid`):** Letters stay 100% on your machine by default. In `hybrid`, only failed local gates escalate (low OCR confidence/handwriting/unresolved checksum, twice-failing translation guard, invalid analysis JSON/empty actions, or close classifier tiebreak). In `local_only`, zero external calls ever execute.
- **Fail-Closed PII Guard (`CLOUD_MASK_PII=true`):** If an `LLM_API_KEY` is present while `CLOUD_MASK_PII=false`, ScanLingo refuses to start or run cloud calls. Before any outbound text call, `ReversiblePiiMasker` substitutes person names, street addresses, recipient postcodes/cities, IBAN/BIC, phones, emails, reference numbers, plates, DOBs, and logins/PINs with typed placeholders (`[PERSON_1]`, `[IBAN_1]`, `[ADDR_1]`, …). Exact masked payloads appear in the UI **"What Was Sent"** audit viewer.
- **Zero-Retention & API Policy:** When `CLOUD_ZERO_RETENTION=true` (default), OpenAI requests include `store=false` (disabling server-side storage/eval logging on top of OpenAI API's zero-training default). Set `CLOUD_ENABLED=false` or `LLM_MODE=local_only` to hard-block egress.
- **Opt-In Masked-Crop Vision (`CLOUD_VISION_ENABLED=false`):** Never sends full pages by default. Sends EXIF-stripped crops only for failed local regions, with person photos and QR codes blurred. Any recovered IBAN/date/amount must pass deterministic validators and is labeled `model-read`. Full-page scans require explicit confirmation.
- **Budget & Circuit Breaker Caps:** `CLOUD_MAX_USD_PER_DOC` (default `$0.10`) and `CLOUD_MAX_TOKENS_PER_DOC` (`40,000`) stop overspend and fall back cleanly to local Ollama / deterministic L1.

---

## Settings Reference (`backend/.env`)

| Variable | Default | Purpose |
|---|---|---|
| `DEBUG` | `0` | Save intermediate stage artifacts under `data/debug/<doc_id>/` when `1` |
| `CONFIG_DIR` | `../config` | Registry root (`doc_types/`, `labels_de.yaml`, `labels_en.yaml`, `phrases_de.yaml`, `phrases_en.yaml`, `statutes.yaml`, `authorities.yaml`, `risk_rules.yaml`, `action_templates/`) |
| `GLOSSARY_PATH` | `../config/glossary_de_en` | Domain glossary folder (1,750+ DE→EN terms across YAML files) |
| `MASK_SENSITIVE` | `true` | Mask IBANs, PINs, Steuer-IDs, DOBs across UI & default exports |
| `INCLUDE_SENSITIVE_IN_EXPORT` | `false` | Permit unmasked values only when explicitly enabled or toggled (`?include_sensitive=true`) |
| `RETENTION_DAYS` | `30` | Retention window used by `POST /api/v1/documents/purge-expired` |
| `POSTAL_DAYS` | `3` | Explicit assumption for `ab Zugang/Bekanntgabe` relative deadline estimation |
| `HOLIDAY_REGION` | `BW` | Regional public-holiday shift notice calendar (e.g. `BW`, `BY`, `BE`) |
| `TARGET_LANGUAGE` | `en` | Translation target language parameter (default English) |
| `OCR_ENGINE` | `auto` | `auto` -> `paddleocr` -> `tesseract` -> `rapidocr` -> `german_ocr_vlm` |
| `PADDLE_LANG` | `de` | PaddleOCR language flag (`de` on PP-OCRv5 / `german` on 2.x) |
| `OCR_RETRY_CONF_THRESHOLD` | `0.80` | Retry preprocessing (`adaptiveThreshold` + `1.5x` upscale) below threshold |
| `LLM_MODE` | `hybrid` | `local_only` \| `hybrid` (local first, cloud on gate failures) \| `cloud_preferred` |
| `LLM_PROVIDER` | `ollama` | `ollama` (local) or `openai` / `openai_compatible` / `anthropic` / `gemini` |
| `LLM_MODEL` | `qwen2.5:7b-instruct` | Primary local Ollama chat model |
| `LLM_MODEL_TEXT` | `gpt-4o-mini` | Cloud text translation/analysis model when escalation enabled |
| `LLM_MODEL_VISION` | `gpt-4o-mini` | Cloud vision crop transcription model (only when `CLOUD_VISION_ENABLED=true`) |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Cloud OpenAI-compatible API endpoint base URL |
| `LLM_API_KEY` | *(empty)* | Cloud LLM API key (empty by default; stored only in gitignored `.env`) |
| `OLLAMA_FALLBACK_MODEL` | `qwen2.5:3b` | Auto-fallback local model when 7B is not yet pulled |
| `FAST_MODE` | `false` | Bypass LLM JSON pass: literal translation + Stage 9 deterministic summary |
| `CLOUD_ENABLED` | `true` | Allow cloud escalation when `LLM_API_KEY` is non-empty and `LLM_MODE != local_only` |
| `CLOUD_VISION_ENABLED` | `false` | Strict opt-in masked-crop transcription for failed handwriting/OCR regions |
| `CLOUD_MASK_PII` | `true` | Mandatory fail-closed reversible PII tokenization before cloud egress |
| `CLOUD_ZERO_RETENTION` | `true` | Send `store=false` zero-retention flags where supported |
| `CLOUD_MAX_USD_PER_DOC` | `0.10` | Per-document USD budget ceiling before automatic local fallback |
| `CLOUD_MAX_TOKENS_PER_DOC` | `40000` | Per-document cloud token budget ceiling |
| `CLOUD_TIMEOUT_S` | `45.0` | Cloud HTTP call timeout in seconds |
| `CLOUD_MAX_CROPS_PER_DOC` | `6` | Maximum masked region crops permitted per letter |
