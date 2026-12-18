# Changelog

All notable changes to **ScanLingo** are documented in this file.

## [2026-12-17] Final Phase (P1–P8): Cloud Escalation Layer, Privacy Tokenizer, Input Hardening, New Doc Types, Corpus Eval & Case Threads
- Problem: Add an optional, strictly PII-protected & budget-capped cloud LLM/Vision escalation layer (`OpenAI`, `Anthropic`, `Gemini`, `MockProvider`), harden input handling for real-world corpus failures (already-English machine translations, overlays/UI chrome, 90/180/270 orientation, right-edge crops, plastic-sleeve glare, handwriting, embedded photos blur/exclusion, EPC/GiroCode QR cross-check, perceptual dHash duplicates, closure no-action state, conditional obligations, form checkboxes), add 12 canonical/new doc types, ingest `/tests/corpus/` with stratified dev/test split, add `scanlingo label` & `scanlingo eval --mode --split`, UI audit/mode controls, and optional Case Threads (`P8`).
- Changed:
  - `P1 Provider Layer & Fail-Closed Guard`: Added `backend/app/services/llm/runtime.py` (`LLMUsage`, `CircuitBreaker`, `DocBudgetTracker`, `SpendAggregator`, `StageCache`), upgraded `cloud_providers.py` (`OpenAICompatibleProvider` + `store=false` zero-retention, `AnthropicProvider`, `GeminiProvider`, `MockProvider`, backoff+jitter retries on 429/5xx, key scrubbing), updated `config.py` / `main.py` (`CLOUD_MASK_PII=false` fail-closed when API key set), `health.py` (`GET /api/v1/health/llm`, `POST /api/v1/health/llm/test`).
  - `P2 PII Protection & Prompt Injection Hardening`: Extended `ReversiblePiiMasker` + `scan_outbound_pii_leaks` (`PERSON_N`, `ADDR_N`, `IBAN_N`, `BIC_N`, `PHONE_N`, `EMAIL_N`, `REF_N`, `PLATE_N`, `LOGIN_N`, `PIN_N`, `DOB_N`), added `/prompts/cloud_{translate,analyze,verify,vision_crop}_v1.md` with `<UNTRUSTED_LETTER_TEXT>` delimiters, persisted strictly masked outbound payloads to `audit/<doc_id>_sent_payload.json` + `GET /api/v1/documents/{id}/sent-payload`.
  - `P3 Vision Policy`: Added `backend/app/services/vision.py` (EXIF-stripped masked region crops only, blurred photo/QR regions, crop cap, `"[?]"` illegible marker, validator-gated `model-read` repairs, explicit confirmation requirement for full-page fallback).
  - `P4 Hybrid Escalation Gates`: Added `backend/app/services/escalation.py` and updated `pipeline.py` to support `local_only | hybrid | cloud_preferred` modes with per-stage telemetry ledger (`ProcessingDetails`).
  - `P5 Input Hardening`: Added `backend/app/services/qr_epc.py` (EPC069-12 BCD decoder & IBAN/amount cross-validator), `backend/app/services/ocr/overlay_filter.py` (translator banner & UI-chrome stripper, form checkboxes/fields, perceptual dHash), `config/labels_en.yaml`, `config/phrases_en.yaml`, EN dot-decimal & role cues in `money.py`, EN date parsing / DIN-5008 dateline recognition / slash disambiguation in `dates.py`, stacked EN file/payment-reference cues + street-suffix filter in `identifiers.py`, corporate `GmbH`/`AG`/legal-form header sender extraction in `parties.py`, bare bank-line BIC & EN/international `+49` contact phone extraction in `iban_bank.py` & `citations.py`, specular glare suppression, edge cut-off detection, embedded photo exclusion, handwriting region flagging, and 4-way orientation fallback in `preprocessor.py` & `ocr/factory.py`.
  - `P6 Registry & Closure Polarity`: Updated `authorities.yaml`, `urgency.py` (`none` tier), added `config/action_templates/no_action_closure.yaml` and canonical doc types (`warning_fine_payment`, `fine_reminder`, `fine_closure`, `vehicle_defect_notice`, `debt_collection`, `social_insurance_account_info`, `social_insurance_account_opening`, `social_insurance_reminder`, `minijob_payment_order`, `residence_confirmation_form`, `form`).
  - `P7 Corpus, Eval & UI + P8 Case Threads`: Extracted 18 files from `imge.zip` into gitignored `tests/corpus/images/` with stratified hash split `tests/corpus/manifest.yaml` (11 dev / 6 test / 1 duplicate) and initial draft YAMLs (`reviewed: false`); added `scanlingo label`, extended `scanlingo eval --mode --split`; added `backend/app/services/threads.py` (`GET /api/v1/documents/threads`); upgraded `Workspace.tsx`, `IntelligencePanel.tsx`, `lib/api.ts`, `types/document.ts`, `frontend/e2e/scanlingo_cloud_ui.spec.ts`, `README.md`, and `.gitignore`.
- Tests verified:
  - `ruff check .` & `mypy app scanlingo --strict` (`65 source files`): `All checks passed!`, 0 issues.
  - `pytest -v --tb=short`: `89 passed`.
  - `scanlingo eval --set regression --mode local_only`: `41/41` (`1.0`, `image45_ocr_cer: 0.0069`, 0 leaks); `scanlingo eval --set synthetic --count 520`: `1.0` F1 & cls acc (0 PII/placeholder/number leaks).
  - Frontend: `npx tsc --noEmit` (0 errors), `vitest run` (`3 passed`), `npx playwright test e2e/scanlingo_cloud_ui.spec.ts` (`1 passed in 12.4s`).
- API/Data impact: Additive response fields (`processing_details`, `conditions`, `form_fields`, `qr_payments`, `no_action_required`, `duplicate_of_doc_id`, `model_read_fields`, `vision_requires_confirmation`), `GET /api/v1/health/llm`, `POST /api/v1/health/llm/test`, `GET /api/v1/documents/{id}/sent-payload`, `GET /api/v1/documents/threads`.
- UX impact: Dual Local/Cloud status badges, Test Cloud probe, per-letter AI mode + consent modal, masked vision crop confirmation, What Was Sent viewer, Processing Details ledger, No Action Required card, Conditions table, and QR verified badge.
- Known risk/follow-up: Corpus ground-truth YAMLs in `tests/corpus/labels/` remain `reviewed: false` until interactively confirmed by user via `scanlingo label` or direct review; rotate the OpenAI API key shared in chat history after verification.

## [2026-12-15] Phases 1–3 + Enterprise Architecture (100 GB / 1,000–2,000 Concurrent Users)
- Problem: Build ScanLingo's industry-ready German Letter OCR, Simple English translation + download, and structured intelligence extraction pipeline (Phases 1–3) plus 100 GB / 1,000–2,000 concurrent-user enterprise architecture.
- Changed:
  - `docs/ARCHITECTURE.md` (and saved copy in `C:\Users\Varad\Downloads\ScanLingo_Enterprise_Architecture.md`): Load balancer topology, algorithmic time/space complexity (`O(1)` rate limit/streaming, `O(log N + k)` keyset cursor pagination), 100 GB PostgreSQL 16 + PgBouncer + MinIO management, 4-stage German OCR accuracy pipeline, and defense-in-depth security layers.
  - `PRODUCT.md`, `DESIGN.md`, `.env.example`, `.gitignore`, `CHANGELOG.md`: Impeccable Operate-mode context, design tokens, and safe config template.
  - `backend/`: FastAPI `/api/v1/` API (`health`, `ready`, `documents`), SQLite WAL via SQLAlchemy 2.0, `LocalStorageBackend` (magic bytes, 20 MB cap, EXIF strip, PDF active-content check, corrupt PNG `SyntaxError` -> `400 CORRUPT_IMAGE`), OpenCV/Pillow preprocessor (`2048px` cap), pluggable OCR (`RapidOCR`, `Tesseract deu`, `pypdf`, `Keyvan/german-ocr-3.1` Ollama VLM), dual-mode LLM (`Ollama` local + `API Key` OpenAI/Gemini with PII redaction), German->Simple English translator, `.txt`/`.md`/`.docx` exporter, and deterministic German date/EUR/IBAN/quote intelligence validator.
  - `frontend/`: Decoupled Next.js + React + TypeScript (`strict: true`) Operate-mode workspace (`UploadZone`, `Workspace`, `IntelligencePanel`, `lib/api.ts`), Vitest unit test, and headless Playwright E2E spec.
- Tests verified:
  - `mypy app --strict`: 0 issues across 31 files
  - `ruff check app tests`: All checks passed
  - `pytest -v --tb=short`: 11 passed (including corrupt PNG CRC rejection)
  - `tsc --noEmit` & `npm run lint` & `vitest run`: 1 passed (Vitest)
  - Headless Playwright (`e2e/scanlingo_phases_1_to_3.spec.ts`): 1 passed against live FastAPI + Next.js + mock Ollama server
- API/Data impact: yes — `/api/v1/health`, `/api/v1/ready`, `/api/v1/documents*`, SQLite WAL tables (`documents`, `extractions`, `generated_files`, `audit_logs`).
- UX impact: yes — full Operate-mode upload, bilingual German/English split view, English `.txt`/`.docx` download, and structured intelligence panels.
- Known risk/follow-up: Phase 4 (exact-format document generator) awaits user-supplied sample German letters and target output document format; Phase 5 will add auth/RBAC, Redis/ARQ workers, Nginx LB, and PostgreSQL+MinIO compose profile.

## [2026-12-15] Multi-Language Technical Design & Plan Approval Document (SCANLINGO-TDD-001)
- Problem: Produce a team-shareable, approval-ready Technical Design Document expanding ScanLingo to Top-20 multi-language correspondence (including Arabic RTL, Spanish, Polish, German, English) with an upfront Source->Target language selector, 100 GB / 1,000–2,000 concurrent-user architecture, load balancers, security layers, detailed API key specs, and a stage-gated review plan without calendar deadlines or day counts.
- Changed:
  - `docs/TECHNICAL_DESIGN_AND_APPROVAL.md` (and `C:\Users\Varad\Downloads\ScanLingo_Technical_Design_And_Approval.md`): Full 10-section TDD covering business problem, Top-20 language matrix (with RTL Arabic requirements), FR/NFR matrix, L7 LB & algorithmic complexity, verified GitHub open-source components, detailed Ollama / Gemini / OpenAI API key specs, 100 GB PostgreSQL + MinIO management, 5-layer security, and stage-gated review roadmap.
  - `scripts/generate_tdd_docx.py`: Reproducible `python-docx` generator embedding a crisp 2200x1240 architecture flow diagram PNG, styled headers/footers with page numbering, aligned tables (`tblHeader`, `cantSplit`), callouts, and approval sign-off matrix.
  - `docs/ScanLingo_Technical_Design_Document.docx` (and `C:\Users\Varad\Downloads\ScanLingo_Technical_Design_Document.docx`): Team-shareable Word deliverable (`237,252` bytes).
  - `backend/tests/test_tdd_docx.py`: Added `.docx` and architecture diagram verification tests.
- Tests verified:
  - `mypy app ..\scripts\generate_tdd_docx.py --strict`: `Success: no issues found in 32 source files`
  - `ruff check app tests ..\scripts`: `All checks passed!`
  - `pytest -v --tb=short`: `13 passed in 4.23s`
- API/Data impact: no — documentation and shareable deliverable generation only.
- UX impact: no — specifies planned upfront language-pair selector and Arabic RTL UI for post-approval execution.
- Known risk/follow-up: Pending team sign-off in Section 1 and sample correspondence + exact output template before starting Multi-Language Upgrade & Phase 4–5 implementation.

## [2026-12-15] TDD v1.0-RC2: Clean Orthogonal Flowchart & Single-Language Scope (German -> English)
- Problem: Previous diagram had diagonal arrow overlap across box 3B and included premature Top-20 multi-language scope instead of locking v1.0 to 1 language (German -> English) first.
- Changed:
  - `scripts/generate_tdd_docx.py`: Rebuilt `render_architecture_diagram_png()` (`2400x1740`) with strict orthogonal gutter routing, flowchart Start/End pills, decision diamonds (`Rate Limit & Auth OK?`, `Magic Bytes & PDF Safe?`, `AI Mode: Ollama vs API?`, `Quote & Date Valid?`), database cylinders, and zero overlapping text; updated document sections to active `German (de) -> English (en)` scope with Multi-Language marked as future expansion.
  - `docs/TECHNICAL_DESIGN_AND_APPROVAL.md`, `docs/ScanLingo_Technical_Design_Document.docx`, `backend/tests/test_tdd_docx.py`, and Downloads copies (`ScanLingo_Technical_Design_Document_v2.docx`, `ScanLingo_Architecture_Flowchart.png`, `ScanLingo_Technical_Design_And_Approval.md`).
- Tests verified: `mypy --strict` (32 files, 0 issues), `ruff check` (all passed), `pytest -v` (`13 passed in 2.25s`), plus visual PNG inspection.
- API/Data impact: no.
- UX impact: no.
- Known risk/follow-up: Ready for team sign-off and Phase 4 sample German documents.

## [2026-12-15] Local Ollama Setup, 3-Template Documentation Suite & Phase 4 Exact-Format Reports
- Problem: Pull local Ollama models (`qwen2.5:3b` and `Keyvan/german-ocr-3.1`) for 16 GB RAM operation, customize ScanLingo's Technical Documentation templates from the team's 5 reference PDFs/ZIPs without calendar deadlines or multi-language scope drift, and deliver Phase 4 exact-format `.docx`/`.pdf` letter reports tuned for the 3 uploaded German letters.
- Changed:
  - Local Ollama & Config (`backend/.env`, `backend/.env.example`): Pulled `qwen2.5:3b` (`1.9 GB`) and `Keyvan/german-ocr-3.1:latest` (`3.4 GB`), configured `.env` defaults (`LLM_PROVIDER=ollama`, `OCR_ENGINE=german_ocr_vlm`, `WORKER_CONCURRENCY=1`, `OLLAMA_KEEP_ALIVE=60s`, `OLLAMA_TIMEOUT_SECONDS=300.0`), and capped VLM preprocessing at `1280px` (`backend/app/services/ocr/german_ocr_vlm.py`) for 16 GB RAM latency safety.
  - Custom Documentation Templates (`scripts/docx_theme.py`, `scripts/generate_templates_docx.py`, `docs/templates/*.docx`, `docs/EXACT_TEMPLATE_SPEC.md`, synced to `C:\Users\Varad\Downloads\ScanLingo_Templates\`): Built 3 ScanLingo `.docx` templates (`System_Design_Document_Template.docx`, `API_Reference_Guide_Template.docx`, `Integration_Guide_Template.docx`) combining Docsie (`Metadata`, `Item|Details|Owner|Status`, `Review and Signoff`), FDP (`FR/NFR`, `Accuracy & Validity`, `Failure Contingencies`, config parameters), and QuEST (`Simplified English` clarity + six-stage authoring workflow) with active `German (de) -> English (en)` scope and zero deadlines/days.
  - Phase 4 Parsers & Exact Reports (`backend/app/schemas/document.py`, `backend/app/services/extractor.py`, `backend/app/services/exporter.py`, `backend/app/services/llm/base.py`, `backend/app/routers/documents.py`): Added deterministic normalization for split `EUR | Ct` tax tables (`940 | 50` -> `940,50 EUR`, `9 | 00` -> `9,00 EUR`), short `DD.MM.YY` dates, relative German deadlines (`"innerhalb einer Woche"`), `Steuernummer`/`Aktenzeichen`/`Verwendungszweck`/`Gläubiger-ID`, vehicle plates, portal `URL + Login + masked PIN` extraction, `GeneratedFile` DB + storage persistence + GDPR cascade delete cleanup, and `exact_report_docx` / `exact_report_pdf` (via `fpdf2` UTF-8 TTF).
  - Frontend Triage UI (`frontend/src/types/document.ts`, `frontend/src/lib/api.ts`, `frontend/src/components/IntelligencePanel.tsx`, `frontend/src/components/Workspace.tsx`, `frontend/e2e/scanlingo_phases_1_to_3.spec.ts`): Displayed relative deadline labels, `Verwendungszweck`, Creditor ID, vehicle plates, masked portal credentials, and `Exact Report (.docx)` / `Exact Report (.pdf)` download actions.
  - Tests (`backend/tests/test_phase4_templates_and_letters.py`): Added verification for the 3 `.docx` templates, 3 real German letter fixtures, PIN PII redaction, and `exact_report_docx` / `exact_report_pdf` + GDPR purge.
- Tests verified:
  - `ruff check app tests ..\scripts` & `mypy app ..\scripts --strict`: verified post-final-edit cleanly.
  - `pytest -v --tb=short`: 16 passed.
  - Frontend `tsc --noEmit`, `npm run lint`, `vitest run --run`: 1 passed; Playwright E2E (`e2e/scanlingo_phases_1_to_3.spec.ts`): 1 passed against mock Ollama + mock OCR + live FastAPI/Next.js.
- API/Data impact: yes — additive fields (`is_relative`, `payment_reference`, `creditor_id`, `vehicle_plates`, `portals`), `exact_report_docx`/`exact_report_pdf` download formats persisting into `generated_files`, and GDPR delete cascade over generated artifacts.
- UX impact: yes — official letter triage metadata display and exact correspondence `.docx`/`.pdf` download buttons.
- Known risk/follow-up: On 16 GB CPU/shared-VRAM laptops, `Keyvan/german-ocr-3.1` VLM image transcription can exceed 180s latency (180s ReadTimeout observed prior to adding the `1280px` VLM cap and `300s` timeout); consider adding fast CPU OCR (`rapidocr-onnxruntime` or `Tesseract deu`) when low-latency desktop scanning is needed, or swapping `LLM_PROVIDER=api` + `LLM_API_KEY` for cloud speed.

## [2026-12-15] Hotfix: RapidOCR Auto Routing & Bounded Ollama Timeout Handling
- Problem: Uploading a live German letter scan timed out after 300s (`httpx.ReadTimeout` -> HTTP 500) because `Keyvan/german-ocr-3.1` generated 1,194+ tokens at 6.56 t/s without a token cap and `rapidocr-onnxruntime` was not installed yet.
- Changed:
  - Installed `rapidocr-onnxruntime` (`1.2.3`) + `opencv-python` + `onnxruntime` into `backend/.venv` and set `OCR_ENGINE=auto` in `backend/.env` and `backend/.env.example` (~15s real German letter OCR vs >300s VLM timeout).
  - `backend/app/services/ocr/german_ocr_vlm.py` & `backend/app/services/llm/ollama_provider.py`: Added `num_predict` (`700` VLM / `1400` LLM), `repeat_penalty`, and clean `httpx.TimeoutException` -> `RuntimeError` recovery messages.
  - `frontend/src/components/Workspace.tsx`: Surfaced actionable timeout/connectivity recovery guidance and refreshed document state on failed runs.
  - `backend/tests/test_phase2_ocr_translation.py`: Added mocked tests verifying token caps and `ReadTimeout` error conversion.
- Tests verified: `ruff check` (`0`), `mypy --strict` (`35 files, 0 issues`), `pytest -v` (`17 passed`), `tsc --noEmit` / `eslint` / `vitest` (`1 passed`), plus live RapidOCR latency check (`15.06s`, `1,794 chars`).
- API/Data impact: no breaking schema changes.
- UX impact: minor — clearer error banner and ~20x faster local OCR turnaround.
- Known risk/follow-up: Monitor `RapidOCR` umlaut accuracy (`ß` -> `B` edge cases on compressed phone photos) cleanly handled downstream by `qwen2.5:3b` context repair.

## [2026-12-15] Phase 2-3 Accuracy Upgrade: Row-Sorted OCR, De-Hyphenation & German Legal Glossary
- Problem: RapidOCR raw line outputs lacked horizontal table row grouping, wrapped German compound words remained hyphenated across lines, and Pass 1/Pass 2 Ollama prompts lacked an authoritative German administrative/legal glossary and literal translate-only constraints.
- Changed:
  - `backend/app/services/ocr/text_cleaner.py` & `backend/app/services/ocr/factory.py`: Added Y-band row sorting (`sort_ocr_boxes_by_rows`, preserving wide tabular column gaps as ` | `) and `clean_german_ocr` (rejoining soft-hyphen wraps `-\n` while protecting codes/plates like `HD-RP`, plus repairing lowercase `ß`->`B` artifacts like `MaaBstr`/`AuBerbetriebsetzung` while preserving `GmbH`).
  - `backend/app/services/glossary.py`: Added shared German legal/tax/traffic glossary (`Anhörungsbogen`, `Bußgeldverfahren`, `Ordnungswidrigkeit`, `OWiG`, `StPO`, `Mahnung`, `Säumniszuschlag`, `Vollstreckung`, `Außerbetriebsetzung`, `Verwendungszweck`).
  - `backend/app/services/translator.py`, `backend/app/services/extractor.py`, `backend/app/services/pipeline.py`: Wired `clean_german_ocr` into the pipeline, enforced strict `temperature=0` numbered-section literal translation (`Translate ONLY`), and supplied both cleaned German OCR + literal English translation + legal glossary to Pass 2 extraction.
  - `backend/tests/test_phase2_ocr_translation.py` & `backend/tests/test_phase3_intelligence.py`: Added tests for Y-band row sorting, de-hyphenation, `ß` repair, `Translate ONLY` + `[Section N]` tagging, and Pass 2 dual-input glossary prompts.
- Tests verified: `ruff check` (`0`), `mypy --strict` (`37 source files, 0 issues`), `pytest -v` (`19 passed`), live `RapidOCR + clean_german_ocr` check on *Finanzamt Heidelberg* scan.
- API/Data impact: no breaking schema/route changes (`extractions.raw_german_text` stores cleaned row-sorted German text).
- UX impact: improved table/translation fidelity and fewer false quote warnings on local Ollama (`qwen2.5:3b`).
- Known risk/follow-up: Next milestones cover Phase 4 inline field editing/audit log UI and Phase 5 Redis/ARQ + Nginx LB + Auth + PostgreSQL/MinIO stack after API-key switch is ready.


## [2026-12-16] 11-Stage Deterministic Pipeline, PaddleOCR Worker & Golden Letter Verification
- Problem: `rapidocr` fused tokens without box geometry, aggressive CLAHE amplified back-side letter bleedthrough on phone photos, 2-column headers merged across columns, local LLM JSON failures dumped raw OCR, `StPO`/`Anhörungsbogen`/statement-date mistakes slipped into reports, and full `7B` Qwen outputs were unchunked and unverified.
- Changed:
  - Isolated Stage 2 PaddleOCR (`backend/app/services/ocr/paddle_ocr.py`, `backend/app/services/ocr/paddle_worker.py`): Created dedicated Python 3.12 worker venv (`backend/.venv312`) running `paddlepaddle 3.3.1` + `paddleocr 3.8.0` (`PP-OCRv5_mobile_det` + `latin_PP-OCRv5_mobile_rec`, Windows CPU `enable_mkldnn=False`, process-isolated so RAM frees immediately after OCR) with low-confidence (`<0.80`) adaptive retry and Tesseract fallback.
  - Stage 0 Ingest & Stage 1 OpenCV Preprocess (`backend/app/services/ingest.py`, `backend/app/services/preprocessor.py`): Added PyMuPDF coordinate-preserving text PDF extraction vs 300 DPI rasterization, per-document `DEBUG=1` artifact writer, perspective warp, deskew, >=30px upscaling, black redaction box masking, QR decode, and adaptive contrast normalization (preventing white-paper back-page bleedthrough amplification).
  - Stage 3–4 Layout & Dictionary Repair (`backend/app/services/ocr/layout.py`, `backend/app/services/ocr/text_cleaner.py`): Split 2-column headers before horizontal row joining, rejoined hyphenated wraps, merged `EUR | Ct` grid columns (`940 | 50` -> `940,50 EUR`), filtered print footers/`file:///`/margin junk, and added `symspellpy` + domain glossary text repair.
  - Stage 5–6 Deterministic Extractors & Classifier (`backend/app/services/extractors/`, `backend/app/services/classifier.py`): Built source-of-truth modules for IBAN (`mod-97` + masking), BIC/Creditor-ID/`Verwendungszweck`/`Steuernummer`/`Aktenzeichen`, validated dates (`30.02.` rejected, role classification + relative/estimated/OVERDUE deadlines), money + `§ 240 AO` late-fee reconciliation, plates/speeds/law citations/masked portal logins, and 12-type rule-first document classification.
  - Stage 7–11 LLM Abstraction, Translation, Analysis, Fallback, Validator & Dual Reports (`backend/app/services/llm/`, `translator.py`, `analyzer.py`, `validator.py`, `pipeline.py`, `exporter.py`, `prompts/*.md`, `data/glossary_de_en.yaml`): Added `LLMProvider` abstraction (`OllamaProvider` default `qwen2.5:7b-instruct` with `LLM_API_KEY=` empty + OpenAI/Anthropic/Gemini stubs and `ReversiblePiiMasker`), chunked literal translation with `⟦E#⟧` protection + bracket normalization + negation/echo guards + `opus-mt` fast mode, JSON-schema structured analysis with `json_repair` and deterministic template fallback, numeric/entity verification notices, and `cleaned_german_docx` / `cleaned_german_txt` alongside English + Exact-Format `.docx`/`.pdf` exports.
  - Frontend & Golden Tests (`frontend/src/`, `backend/tests/test_golden_letters.py`, `backend/tests/samples/`, `scripts/measure_accuracy.py`, `README.md`): Surfaced `Fast Mode` toggle, `OVERDUE`/`Est.` deadline badges, contact officer, citations, masked IBAN/PIN details, and `Clean German (.docx)` + `Export JSON` downloads; added Golden letter benchmarks for *Finanzamt Heidelberg Mahnung* and *Rhein-Neckar-Kreis Anhörung*.
- Tests verified:
  - See post-edit checks (`ruff check`, `mypy --strict`, `pytest`, `measure_accuracy.py`, `tsc`, `eslint`, `vitest`, and live server/PaddleOCR verification).
- API/Data impact: yes — additive schema fields (`payment_breakdown`, `citations`, `contact_person`, `doc_type`, `is_overdue`, `is_estimated`, `prompt_versions`), `fast_mode` request option, and `cleaned_german_txt` / `cleaned_german_docx` / `exact_json` download formats.
- UX impact: yes — triage badges (`OVERDUE`, `(Est.)`), contact officer, legal citations, `Fast Mode`, and `Clean German (.docx)` / `Export JSON` actions.
- Known risk/follow-up: On 16 GB CPU-only hosts, full uncached `qwen2.5:7b-instruct` Stage 7+8 generation runs at ~4.3 tokens/sec (~2–4 min/page depending on chunk count); `Fast Mode` (`opus-mt`/deterministic summary) or cloud `LLM_API_KEY` gives sub-minute turnaround.

## [2026-12-16] Image_45 P0–P2 Fixes, Box Key-Value Layout & `scanlingo.eval` Harness
- Problem: Real test on Image_45 (Landratsamt Rhein-Neckar-Kreis compulsory insurance notice) exposed `⟦E2⟧` placeholder leaks from single-occurrence replacement and org-name tokenization; empty `action_points`; missed `letter_date`, `Aktenzeichen`, vehicle make/type/class/plate, `Bearbeiter/in`, role-labeled phones/faxes, and opening hours from fused KV blocks; coarse `insurance_health` mis-classification; wrong `Fälligkeitstag` & `"before"` deadline preposition; non-contiguous `" | "` risk quotes; uncleaned German outputs; garbled email domains; `| -` / `()` report artifacts; and missing `scanlingo.eval` harness.
- Changed:
  - P0-1 (`backend/app/services/translator.py`, `exporter.py`, `pipeline.py`): Restricted placeholders strictly to factual entities (never org/person names), switched `restore_entities` to global `.replace()`, bound German date governing phrases (`bis zum` -> `by`, `vor dem` -> `before`) + English preposition audit, and added universal `sweep_leaked_placeholders` gate across `.txt`/`.md`/`.docx`/`.pdf`/`.json` exports.
  - P0-2 & P0-8 (`backend/app/services/extractors/directives.py`, `schemas/document.py`, `analyzer.py`, `pipeline.py`): Added deterministic German directive detector (`alternatives[]`, `constraints[]`, `priority=HIGH` on overdue/`sofort`/consequence), enforced non-empty `action_points` whenever deadlines exist, computed `days_overdue` (54 days for `2026-10-23` at frozen `2026-12-16`), and added overdue alert banner + case-officer contact action.
  - P0-3 & P0-4 (`backend/app/services/ocr/layout.py`, `extractors/{vehicle,parties,identifiers,citations,dates,iban_bank,__init__}.py`): Built geometric box key-value pairing + fused label/orphan `AAU` recovery + Tesseract `deu` opening-hours crop fallback (`[opening hours unclear in scan]`), added `vehicle` extractor (`Fabrikat`, `Fahrzeugtyp`, `Fahrzeugart`, `Kennzeichen`), role-labeled + `+49` normalized phones/faxes, `Bearbeiter/in`, `Datum` / `compliance_deadline`, and empty-extractor debug logging.
  - P0-5, P0-6 & P0-7 (`classifier.py`, `directives.py`, `analyzer.py`): Added weighted scorer with `vehicle_registration`, `insurance_notice`, `health_insurance`, `residence_registration`, `court`, `utility`, `bank`, `employer`, etc. (`top_candidates` logging), separated deadline vs non-deadline roles, contiguous `Lxxx-Lyyy` risk quotes, `HIGH` severity enforcement, and `"Risks & Consequences"` naming.
  - P1-9..12 (`text_cleaner.py`, `data/glossary_de_en.yaml`, `prompts/*_v2.md`, `exporter.py`, `frontend/src/`): Enabled Stage-4 typos/spacing/speckle cleaning + domain-consistent email edit-distance repair (`email auto-corrected from OCR`) + `Corrections applied` log, renamed clean export headings to `"German text (OCR, cleaned)"` (without `[Lxxx]` prefix; appendix kept optional), bumped prompts to `translate_literal_v2` / `analysis_json_v2`, added P1 terms & leftover German checks (`Uhr`, `amtl.`, `Spl.`, `District Office (Landratsamt)`), stripped `| -` / `()` in reports & UI, conditionalized Payment Details when `amount_due_eur` is None (`Authority bank details (no payment requested)`), and surfaced Contacts + Requested Documents cards.
  - P2-13..14 (`backend/scanlingo/eval.py`, `backend/tests/samples/image45.{txt,json}`, `backend/tests/test_golden_letters.py`, `backend/pyproject.toml`): Built `python -m scanlingo.eval` checking all 3 golden letters (`finanzamt_mahnung`, `rhein_neckar_anhoerung`, `image45`), Image_45 OCR CER, zero leaked placeholders, zero invented numbers, and `>=95%` field accuracy gate.
- Tests verified: See post-final-edit checks (`ruff check`, `mypy --strict`, `pytest`, `python -m scanlingo.eval`, `tsc --noEmit`, `eslint`, `vitest`, and live Image_45 Stage 1–6 OCR check).
- API/Data impact: yes — additive Pydantic/TS schema fields (`ActionPoint.alternatives/constraints/title`, `DeadlineItem.days_overdue/inclusive`, `PartyMetadata.vehicle_details/opening_hours/labeled_phones/requested_documents/ocr_corrected_fields/bank_account_holder/amount_due_eur`, `LetterIntelligence.overdue_banner/ocr_corrections/german_numbered_appendix`) and bumped prompt versions (`v2`).
- UX impact: yes — Overdue top alert banner, Contacts & Hours card, Requested Documents list, Option A/B action options, conditional Payment panel, clean German export wording, and `"Risks & Consequences"` card title.
- Known risk/follow-up: On CPU-only local hosts without `transformers`/`opus-mt` installed, uncached multi-pass Qwen2.5-7B calls still run at ~4.5 t/s; deterministic extractors, layout, and exports run fast locally, and cloud `LLM_API_KEY` or `opus-mt` accelerates translation when desired.


## [2026-12-16] Phase 1 (P1): Config Registry, Anti-Overfitting Lint & Regression Suite Migration
- Problem: Domain knowledge (doc types, label synonyms, temporal/obligation phrases, statute abbreviations, authority patterns, risk triggers, action templates, glossary) was scattered across hardcoded Python modules, and sample letter tokens appeared in code comments, regexes, and docstrings rather than isolated regression fixtures.
- Changed:
  - Externalized configuration registry into `/config/`: created `config/labels_de.yaml`, `config/phrases_de.yaml`, `config/statutes.yaml`, `config/authorities.yaml`, `config/risk_rules.yaml`, `config/action_templates/{pay_by_deadline_with_reference,prove_or_comply_alternatives,verify_and_respond_hearing,review_informational_or_refund}.yaml`, `config/doc_types/{tax_reminder,fine_hearing,vehicle_registration,other}.yaml`, and `config/glossary_de_en/core.yaml`, backed by `backend/app/services/config_registry.py` (`load_config_registry`).
  - Updated settings & glossary loader: added `include_sensitive_in_export`, `retention_days`, `postal_days`, `holiday_region`, `target_language`, `config_dir`, and multi-YAML directory `glossary_path` in `backend/app/config.py`, and updated `backend/app/services/glossary.py` to load all `config/glossary_de_en/*.yaml` files.
  - Added `/data/real/{dev,test}/.gitkeep` and `.gitignore` exclusions for local user scans (`data/real/`, `data/storage/`, `data/debug/`, `backend/data/`, `*.db*`).
  - Migrated the three golden sample letters (`finanzamt_mahnung`, `rhein_neckar_anhoerung`, `image45`) from `backend/tests/samples/` to `backend/tests/regression/`, updated `backend/tests/test_golden_letters.py`, `backend/scanlingo/eval.py` (`--set regression|dev|test|synthetic`), and `scripts/measure_accuracy.py`.
  - Purged sample-specific tokens across `backend/app/` and added `backend/tests/test_anti_overfitting_lint.py` enforcing zero banned sample tokens in `backend/app`, `backend/scanlingo`, `prompts`, `config`, and `frontend/src`.
- Tests verified: `ruff check` (`0` errors), `mypy --strict` (`59` files, `0` issues), `pytest -v --tb=short` (`27 passed`), `python -m scanlingo.eval --set regression` (`41/41` fields = `1.0`), and `scripts/measure_accuracy.py` (`1.0` across all 3 regression letters).
- API/Data impact: additive config settings only (`POSTAL_DAYS=3`, `HOLIDAY_REGION=BW`, `INCLUDE_SENSITIVE_IN_EXPORT=false`, `RETENTION_DAYS=30`, `TARGET_LANGUAGE=en`, `CONFIG_DIR=../config`).
- UX impact: none in P1 (UI schema-driven cards and bounding-box highlight arrive in P6).
- Known risk/follow-up: Ready for user gate approval before starting Phase 2 (`P2` — ingest, preprocessing, OCR, and multi-page/table/column layout generalization).


## [2026-12-16] Phase 2 (P2): Multi-Page Batch Ingest, Shadow Normalizer & Generic DIN 5008 Layout
- Problem: Layout and ingest only handled single-page inputs reliably, left repeated multi-page headers/footers un-deduplicated, mixed side-by-side body boxes or vertical margin strips with body prose, and lacked uneven-lighting shadow normalization and unreadable/non-German input detection.
- Changed:
  - `backend/app/services/preprocessor.py`: Added morphological background shadow removal (`_remove_uneven_shadows`) triggered only when illumination gradient std exceeds threshold.
  - `backend/app/services/ingest.py` & `backend/app/services/ocr/factory.py`: Added `ingest_batch_inputs`, `run_batch_ocr`, `detect_page_order_number` (`Seite x von y` / `Blatt n`), `order_multipage_lines`, and `assess_text_scope_and_language` (`is_unreadable`, `detected_language`).
  - `backend/app/services/ocr/layout.py`: Added vertical margin filter (`_is_rotated_vertical_box`), multi-page furniture deduplication + `P{page}-L{idx}` IDs, multi-line right-hand KV continuation attachment, `/config/labels_de.yaml` registry label loading, unrelated two-column cluster splitting, hyphenated URL/email rejoin, DIN 5008 block classification, and `LayoutTable` extraction.
  - `backend/tests/test_phase2_layout_and_ingest.py`: Added 4 positive + negative tests for multi-page ordering/dedup, unreadable/non-German detection, vertical/KV/2-column/URL layout, and shadow removal.
- Tests verified: `ruff check` (`0` errors after import reorder), `mypy --strict` (`59` files, `0` issues), `pytest -v --tb=short` (`31 passed`), `python -m scanlingo.eval --set regression` (`41/41`).
- API/Data impact: additive fields on `IngestResult`/`OCRResult` (`detected_language`, `is_unreadable`) and `LayoutResult` (`tables`, `has_back_page_reference`).
- UX impact: none in P2.
- Known risk/follow-up: Moving to Phase 3 (`P3`) — generic entity, deadline, and money engines + property tests.


## [2026-12-16] Phase 3 (P3): Entity, Deadline & Money Engines + Property Tests
- Problem: Identifiers missed 11-digit Steuer-ID checksums and domain-wide reference labels, IBAN mod-97 only handled DE, refunds could be confused with amounts due, and deadline roles lacked `objection_deadline`, configurable `postal_days`, weekend shift notes, and `hypothesis` property checks.
- Changed:
  - `backend/app/services/extractors/common.py`: Added `SensitivityClass` (`secret`, `identifier`, `financial`, `personal`, `public`).
  - `backend/app/services/extractors/iban_bank.py`: Generalized ISO 13616 `validate_iban_mod97` across SEPA IBAN lengths, added Gläubiger-ID guard, and added ISO/IEC 7812 `validate_luhn` masked payment card detection.
  - `backend/app/services/extractors/identifiers.py`: Added ELStAM `validate_steuer_id`, label-aware extractors (`Rechnungsnummer`, `Kassenzeichen`, `Mandatsreferenz`, `Versicherungsnummer`, `Zählernummer`, `BG-Nummer`, `AZR-Nummer`, `FIN`, `eVB`), and generic `other_references` preservation.
  - `backend/app/services/extractors/dates.py`: Added `objection_deadline`, `validity`, `effective_date`, `vom ... bis ...` date range period handling, `DD.MM.` year inference, German number-word durations, configurable `postal_days` + `holiday_region` weekend/holiday shift notices, and protected reference-embedded dates.
  - `backend/app/services/extractors/money.py`: Added mandatory `direction` (`pay` / `receive` / `info`), `CHF`/`USD`/`GBP`/`Euro` support, trailing minus / `Soll` / `Haben` handling, and separated `refund_amount` so refunds never populate `total_amount`.
  - `backend/app/services/extractors/citations.py`: Expanded citation pattern (`§`/`Art.`/`Satz`/`BKatV`/statute list) verified against `/config/statutes.yaml`.
  - `backend/tests/test_phase3_engines_property.py`: Added 7 `hypothesis` property-based and negative unit tests.
- Tests verified: `ruff check` (`0` errors), `mypy --strict` (`59` files, `0` issues), `pytest -v --tb=short` (`38 passed`).
- API/Data impact: additive fields (`MoneyAuditResult.refund_amount/net_direction`, `IdentifiersBundle.steuer_id/.../other_references`, `ExtractedDateFact.days_remaining/shift_note/estimation_formula`).
- UX impact: none in P3.
- Known risk/follow-up: Moving to Phase 4 (`P4`) — 40+ document type YAMLs, 1,500+ glossary entries, and registry-driven multi-label classifier.


## [2026-12-16] Phase 4 (P4): 58 Doc-Type Registry, 1,759 Glossary Terms & Multi-Label Classifier
- Problem: Classifier rules and field requirements were hardcoded in Python for 15 types, glossary only had ~90 terms, and domain rules (housing, immigration, social benefits, employment, courts, customs, telecom) had no zero-code YAML configs.
- Changed:
  - Added 54 domain document-type YAML specs (`config/doc_types/*.yaml`, 58 total types covering tax office, traffic fines, vehicles, immigration, residence, health/pension/care insurance, employment/Jobcenter, housing, utilities/GEZ, banks/SCHUFA, insurance claims, courts/bailiffs/collection, education/BAföG, invoice, telecom, customs, marketing, and `other`).
  - Added 6 reusable domain action templates (`config/action_templates/*.yaml`).
  - Expanded `/config/glossary_de_en/*.yaml` across 8 domain modules + `core.yaml` to **1,759 unique German->English entries** including abbreviations.
  - Replaced hardcoded rules in `backend/app/services/classifier.py` with registry-driven scoring, multi-label `secondary_types`, dynamic required-field evaluation, `consult_hint` lookup, and `classify_document_with_tiebreak`.
  - Added `backend/tests/test_phase4_classifier_registry.py`.
- Tests verified: `ruff check` (`0` errors after wrap fix), `mypy --strict` (`59` files, `0` issues), `pytest -v --tb=short` (`40 passed`), `python -m scanlingo.eval --set regression` (`41/41`), anti-overfitting lint passed across all 58 YAML doc types & 1,759 glossary entries.
- API/Data impact: additive fields on `DocumentClassification` (`doc_label`, `secondary_types`, `score_breakdown`, `consult_hint`, `used_llm_tiebreak`).
- UX impact: none in P4.
- Known risk/follow-up: Moving to Phase 5 (`P5`) — translation guards, Stage 8 claim-verification pass, urgency engine, and template-based fallback.


## [2026-12-16] Phase 5 (P5): Translation Guards, Claim Verification Pass & Urgency Engine
- Problem: Stage 7 lacked line-count/prohibition/target-language guards, Stage 8 had no second-pass claim verification against cited line IDs, Stage 9 only templated 3 types rather than all registry action templates, and no deterministic explainable urgency scorer existed.
- Changed:
  - `backend/app/services/urgency.py`: Added deterministic `compute_urgency` classifying `info` / `normal` / `soon` / `urgent` / `overdue` with explainable `reasons[]` and overdue banners.
  - `backend/app/services/translator.py`: Added `target_language` / `source_language` passthrough, tightened length-ratio guard (`0.60–1.80`), collapsed `§ §`, normalized `bedroht` (`subject to`), added `darf nicht` prohibition parity check and `_check_source_line_parity`.
  - `backend/app/services/analyzer.py`: Expanded `LLMAnalysisSchema` / `ResolvedAnalysisResult`, added second-pass `_verify_claims_against_lines` dropping unsupported cited claims cleanly, and generalized Stage 9 templates via `/config/action_templates/*.yaml` across all 58 doc types.
  - `backend/app/schemas/document.py`, `backend/app/routers/documents.py`, `backend/app/services/pipeline.py`: Wired `urgency_level`, `urgency_reasons`, `pipeline_level`, `money_direction`, `refund_amount_eur`, `consult_hint`, `your_options`, `constraints`, `rights_and_appeal`, `things_not_in_scan`, and `line_bboxes`.
  - `backend/tests/test_phase5_analysis_urgency.py`: Added 3 unit/async tests covering urgency levels, translation guards, Stage 8 verification drops, and Stage 9 Jobcenter template fallback.
- Tests verified: See Phase 5 gate command results (`ruff check`, `mypy --strict`, `pytest -v`, `scanlingo.eval --set regression`).
- API/Data impact: additive fields on `PartyMetadata` & `LetterIntelligence`.
- UX impact: schema data prepared for P6 UI urgency badges, pipeline tier badge, consult hints, and bounding-box overlays.
- Known risk/follow-up: Moving to Phase 6 (`P6`) — unified privacy masking, schema-driven UI cards, retention/export controls, user field-correction feedback, and frontend Playwright/Vitest/tsc checks.


## [2026-12-16] Phase 6 (P6): Unified Privacy Masking, Field Feedback, Retention & BBox Highlight UI
- Problem: Sensitive values (IBANs, PINs, Steuer-IDs, DOBs) lacked unified cross-export masking and leak scanning, exports had no `include_sensitive` opt-in toggle, there was no user field-correction review log or retention purge endpoint, and the UI did not visualize line bounding boxes or urgency/pipeline-level badges.
- Changed:
  - `backend/app/services/privacy.py` & `backend/app/services/exporter.py`: Added unified `mask_sensitive_text`, `scan_pii_leakage`, and applied masking across `.txt`, `.md`, `.docx`, `.pdf`, clean German, and JSON exports by default (`include_sensitive=false` toggleable).
  - `backend/app/services/pipeline.py`: Deduplicated singular/plural glossary keywords (max 12 per document) and persisted line bounding boxes cleanly.
  - `backend/app/schemas/document.py` & `backend/app/routers/documents.py`: Added `include_sensitive` query toggle on `/download`, `POST /api/v1/documents/{doc_id}/feedback` (`corrections.jsonl` review set), and `POST /api/v1/documents/purge-expired` retention cleanup.
  - `frontend/src/{types/document.ts,lib/api.ts,components/Workspace.tsx,components/IntelligencePanel.tsx}`: Added Urgency & Pipeline Level badges, SVG scan bounding-box overlay triggered by clicking deadlines/actions/risk quotes, refund-direction display, consult hints, unmasked-export toggle, and inline field correction feedback drawer.
  - `backend/tests/test_phase6_privacy_feedback_exports.py` & `frontend/src/components/IntelligencePanel.test.tsx`: Added backend & Vitest tests for masking/leak-scan, feedback endpoint, retention purge, bbox callback, refund rendering, and consult hint display.
- Tests verified: `ruff check` (`0` errors), `mypy --strict` (`61` files, `0` issues), `pytest -v --tb=short` (`45 passed`), `tsc --noEmit` (`0`), `eslint src` (`0`), and `vitest run` (`2 passed`).
- API/Data impact: additive endpoints (`/feedback`, `/purge-expired`) and query toggle (`?include_sensitive=true|false` on `/download`).
- UX impact: clickable scan bbox highlighting, urgency/pipeline-level pills, refund vs payment rendering, consult hint disclaimer, export sensitivity toggle, and inline field feedback form.
- Known risk/follow-up: Moving to final Phase 7 (`P7`) — synthetic letter generator + `albumentations` phone-photo degradations, OCR-noise fuzzing, full `scanlingo.eval` CI gates, `scanlingo new-type` CLI, and README local-run docs.


## [2026-12-16] Phase 7 (P7): Synthetic Benchmark Generator, OCR Fuzzer, CI Gates, `scanlingo` CLI & Docs
- Problem: Generalization across all 58 registry doc types lacked an automated synthetic stress-test corpus, phone-photo degradation pipeline, OCR-noise fuzzer, `new-type` scaffolder CLI, and strict F1/accuracy/PII CI gates.
- Changed:
  - `backend/scanlingo/synthetic.py`: Added deterministic `generate_synthetic_corpus` (520+ letters covering all registry doc types + refund/split-table/no-deadline/footer hard cases), ISO 13616 valid DE IBAN constructor, `fuzz_ocr_noise`, and OpenCV/Pillow `render_degraded_phone_photo`.
  - `backend/scanlingo/eval.py`: Added `--set synthetic --count 520` reporting per-field Precision/Recall/F1 (`amount`, `due_date`, `iban`, `reference_numbers`), `classification_accuracy`, `deadline_role_accuracy`, `ocr_fuzz_recovery_rate`, `leaked_placeholders`, `invented_numbers_in_english`, `pii_leaks`, `top_confusions`, `worst_failures`, and CI failure gates (`critical F1 >= 0.95`, `role >= 0.95`, `classification >= 0.90`, `0` leaks/hallucinated numbers).
  - `backend/scanlingo/cli.py` & `backend/scanlingo/__main__.py`: Added `python -m scanlingo new-type <id>` scaffolding YAML + addendum prompt + pytest stub, and `python -m scanlingo eval`.
  - `backend/tests/test_phase7_synthetic_eval_cli.py`, `backend/requirements.txt`, `README.md`: Added P7 tests, `hypothesis>=6.100`, updated Run Fully Local CLI docs, and documented all new `.env` settings (`CONFIG_DIR`, `POSTAL_DAYS`, `HOLIDAY_REGION`, `RETENTION_DAYS`, `INCLUDE_SENSITIVE_IN_EXPORT`, `TARGET_LANGUAGE`).
- Tests verified: See post-final-edit command outputs (`ruff check`, `mypy --strict`, `pytest -v`, `python -m scanlingo eval --set synthetic --count 520`, `python -m scanlingo eval --set regression`, `tsc --noEmit`, `eslint src`, `vitest run`).
- API/Data impact: CLI-only tooling added; no breaking API schema changes.
- UX impact: none in P7.
- Known risk/follow-up: Real anonymized corpus slots under `/data/real/dev` and `/data/real/test` remain empty until supplied locally by the user (`--set dev` reports ready/empty safely).



## [2026-12-16] Patch Round 3: Generic Geometry KV, Phone Roles, Evidence Invariant, Keyword Stoplist & Offline Retry UX
- Problem: Real L1 offline run exposed geometric info-block KV mismatches (`Aktenzeichen`, fuzzy slash labels, unresolved values), unlabelled `unknown` phones leaking into contacts/actions, unvalidated contact-person tokens, missing Mo–Fr opening-hours completeness flags, missing line-by-line IoU OCR merging and `dropped_lines.json` audit, missing OCR-line evidence invariant, negated documents leaking into `requested_documents`, debt counseling hints on non-debt authority letters, generic urgency example strings, missing action provenance (`from_letter` vs `suggested`), salutation/closing keyword noise, flooded low-confidence notices, and missing offline LLM badge + `Retry translation` UX.
- Changed:
  - `config/{labels_de.yaml,phrases_de.yaml,risk_rules.yaml,doc_types/*.yaml,glossary_de_en/core.yaml}`: Added fuzzy/slash label synonyms, `phone_intro_cues`, `required_action_verbs`, `negation_tokens`, `keyword_stoplist`, `authority_info_line` / `consumer_centre` hints (reserving debt counseling for debt/collection types), and generic glossary entry `Vollzugsdienst`.
  - `backend/app/services/ocr/{paddle_ocr.py,layout.py,text_cleaner.py}`: Added dual-variant line-by-line polygon IoU merge (`merge_ocr_lines_by_iou`) + 2.5x Tesseract crop rescue on header/info boxes, fuzzy whole-token KV block pairing with type compatibility and `unresolved_kv_values` routing, `dropped_lines.json` audit records enforcing readability retention invariants, full-dir glossary loading + compound word split + edit-distance `<= 2` repair, and sentence reflow (`clean_german_reflowed`).
  - `backend/app/services/extractors/{parties.py,citations.py,directives.py,vehicle.py,__init__.py}`: Validated contact persons, added case-insensitive weekday completeness checking (`"(possibly incomplete)"`), prioritized body-cued `contact_phone` / isolated `unknown` numbers, filtered `requested_documents` by sentence polarity + constraints + Option A/B grouping, prioritized deadline+verb directive quotes, and added `provenance` (`from_letter` vs `suggested`, `"as soon as possible"` without deadline when overdue).
  - `backend/app/services/{urgency.py,glossary.py,validator.py,translator.py,analyzer.py,pipeline.py,exporter.py}` & `backend/app/{schemas,routers}/`: Reported matched urgency phrases only, added stoplist + whole-word containment keyword dedup, enforced Stage 10 `verify_extraction_evidence_invariant` and grouped low-confidence notices, wrapped offline `opus-mt` in full `⟦E#⟧` placeholder guards, added live Ollama reachability to `/api/v1/ready`, and added `POST /api/v1/documents/{doc_id}/retry-translation`.
  - `frontend/src/{types/document.ts,lib/api.ts,components/{Workspace.tsx,IntelligencePanel.tsx,IntelligencePanel.test.tsx}}` & `scripts/setup_models.{ps1,sh}`: Added `LLM Online / Offline` topbar badge, `Pending` translation status + `Retry translation` button, collapsible low-confidence notice group, option-grouped requested documents, suggested action provenance pill, hidden `unknown` phones, and offline model installer scripts.
- Tests verified: See post-final-edit outputs (`ruff check`, `mypy --strict`, `pytest -v`, `scanlingo eval --set regression`, `scanlingo eval --set synthetic --count 520`, `tsc --noEmit`, `eslint src`, `vitest run`).
- API/Data impact: Additive backward-compatible fields on `RuntimeCapabilities`, `ActionPoint`, `PartyMetadata`, `LetterIntelligence`, plus `POST /api/v1/documents/{doc_id}/retry-translation`.
- UX impact: Topbar `LLM Online / Offline` badge, Pending translation state + `Retry translation` button, collapsible low-confidence notices, option-grouped requested docs, and suggested action badges.
- Known risk/follow-up: None on unit/synthetic/regression gates; live running FastAPI/Next.js dev servers should be restarted cleanly to serve the newly updated backend and frontend code.


## [2026-12-17] Chunk Sizing, Sub-Split Recovery & Retry-to-L2 Analysis Upgrade
- Problem: Reflowed large German body/header text into a single ~400-word/25-entity chunk caused CPU Ollama translation (`qwen2.5:7b-instruct`) to drop placeholders (`['⟦E5⟧', '⟦E11⟧']`) and exceed timeouts, while `/retry-translation` preserved stale `"LLM unavailable"` notices and kept `pipeline_level` on `L1_DETERMINISTIC`.
- Changed:
  - `backend/app/services/translator.py`: Bounded `chunk_german_paragraphs` to `max_words=110` and `max_entities=6` (splitting long paragraphs on sentence boundaries), passed pure non-prose chunks unchanged, scaled `num_predict` to chunk size, and added sentence/line sub-split recovery before `[translation unavailable]` fallback.
  - `backend/app/services/pipeline.py`: Updated `retry_translation_from_cache` to reuse passed chunk cache, clear stale offline/failure notices when translation succeeds, run Stage 8 `analyze_translated_letter` over cached OCR lines, and upgrade `summary_context`, `action_points`, `risks`, and `pipeline_level` to `L2_LLM`.
  - `backend/tests/test_patch_round3.py`: Added `test_chunk_cap_subsplit_recovery_and_retry_l2_upgrade`.
- Tests verified: See post-edit `ruff check`, `mypy --strict`, `pytest -v --tb=short`, `scanlingo eval --set regression`, and `scanlingo eval --set synthetic --count 520`.
- API/Data impact: None (additive/upgraded state on existing `POST /api/v1/documents/{doc_id}/retry-translation`).
- UX impact: Faster per-chunk translation, full L2 summary/actions after Retry Translation, and clean clearing of resolved offline warnings.
- Known risk/follow-up: None on unit/regression/synthetic gates.
