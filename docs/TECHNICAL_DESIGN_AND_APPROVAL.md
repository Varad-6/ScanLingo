# ScanLingo — Technical Design & Plan Approval Document

**Document ID:** `SCANLINGO-TDD-001`  
**Version:** `1.0-RC2`  
**Status:** `Pending Team Review & Plan Approval`  
**Active Language Scope:** `Single Language Pair: German (de) → English (en)` *(Multi-Language Top-20 scheduled for Future Phase)*  
**Target Scale:** `~100 GB Active Data | 1,000–2,000 Concurrent Users`  
**Local Workstation Baseline:** `16 GB RAM (Single-Node Dev Mode)`  
**Repository Status:** Local workspace initialized (Phases 1–3 complete); Git remote not yet bound

---

## 1. Document Metadata & Team Approval Sign-Off

| Field | Value |
| :--- | :--- |
| **Project Name** | ScanLingo — German Correspondence OCR, Plain-English Translation & Document Intelligence |
| **Document Role** | Solution Architecture, Technical Requirements, API Key Governance & Plan Approval Specification |
| **Primary Stack** | Python 3.12+ (FastAPI, SQLAlchemy 2.0, Pydantic v2) · React / Next.js (TypeScript Strict) |
| **Database & Storage** | SQLite WAL + Local Storage (Dev) → PostgreSQL 16 + PgBouncer + MinIO S3 (Production Scale) |
| **AI / OCR Posture** | Dual-Mode: Local Open-Source (`Ollama` + `RapidOCR` / `Tesseract deu` / `German-OCR`) + Cloud API Key |

### Approval Sign-Off Gate

| Role | Reviewer Name | Focus Area | Decision | Signature / Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Solution Lead / Architect** | `[Assign Lead]` | End-to-End Architecture, LB, Time Complexity | `[ ] Approved` | |
| **Backend & Data Lead** | `[Assign Backend/DBA]` | FastAPI, Workers, 100 GB PostgreSQL & MinIO | `[ ] Approved` | |
| **Security & Privacy Lead** | `[Assign Security]` | Upload Firewall, PII Masking, API Keys, GDPR | `[ ] Approved` | |
| **Frontend & UX Lead** | `[Assign UX]` | Operate-Mode Reading Pane, Downloads, Accessibility | `[ ] Approved` | |
| **Product Owner** | `[Assign PO]` | German Letter Business Scope & Exact Output Format | `[ ] Approved` | |

---

## 2. Executive Summary & Business Problem

### 2.1 Business Problem
Physical German business letters, tax notices (*Finanzamt*), insurance/health letters (*Krankenkasse*), supplier invoices, and legal notices arrive daily on desks. Reading dense bureaucratic German, translating accurately into plain English, extracting deadlines, business problems, and action points, and preparing formatted internal reports manually is slow and risks missed legal deadlines or penalties.

### 2.2 Solution Overview (Current German → English Flow)
1. **Capture / Upload German Letter:** Snap a mobile photo or upload JPEG, PNG, WebP, or PDF (max `20 MB`), hardened via magic-byte inspection and EXIF GPS stripping.
2. **Image Rescue & German OCR:** OpenCV normalizes orientation, skew, contrast, and `2048px` max dimension; OCR extracts German text (`ä, ö, ü, ß`, dates, amounts, reference numbers).
3. **Simple English Translation + Download:** Translates German into clear, everyday English and provides one-click **Download English** (`.txt`, `.md`, `.docx`).
4. **Structured Intelligence Extraction:** Extracts executive context, **action points**, **deadlines & dates**, **keywords**, **business problems/risks**, and **parties/references/amounts**, anchored to verbatim German source quotes (`null`-over-guessing anti-hallucination policy).
5. **Exact-Format Deliverable Generation (Phase 4):** Renders standardized `.docx` / `.pdf` documents matching the organization's exact approved template.

---

## 3. Language Scope (Current Single-Pair vs. Future Multi-Language)

- **Current Release Scope (v1.0 — Active):** Strictly **1 language pair: German (`de`) → English (`en`)**.
  - German-specific optimizations active today: `RapidOCR` / `Tesseract deu` / `Keyvan/german-ocr-3.1`, deterministic German date parser (`DD.MM.YYYY`, `DD. Monat YYYY` → ISO `YYYY-MM-DD`), German EUR currency parser (`1.250,50 €`), masked IBANs (`DE**`), and reference ID extraction (`Aktenzeichen`, `Rechnungsnummer`).
- **Future Expansion (Post-v1.0 — Deferred):** Multi-language upfront **Source → Target** selector (adding Arabic RTL, Spanish, Polish, French, and Top-20 global languages using `PaddleOCR` / `Surya` / `Argos Translate`). Keeping v1.0 focused on German → English lets us ship accuracy and exact-format templates first without premature complexity.

---

## 4. Requirements & Scope Matrix

### 4.1 Scope Boundary

| Category | Status | Scope Details |
|---|---|---|
| **Phases 1–3 Baseline** | Implemented | FastAPI `/api/v1/` API, SQLite WAL + UUID local storage, magic-byte/EXIF/PDF-JS upload firewall, OpenCV `2048px` rescue, pluggable German OCR + Dual Ollama/API LLM, Simple English `.txt`/`.md`/`.docx` download, deterministic German validator, Next.js Operate-mode UI + `pytest` + Playwright E2E |
| **Phase 4 (Exact-Format Doc Gen)** | Next (Pending Samples & Approval) | `docxtpl` + WeasyPrint template engine matching user-supplied German sample letters and exact organizational report structure |
| **Phase 5 (Production Scale)** | Next (On Approval) | Argon2id + HttpOnly JWT auth/RBAC, Nginx/Envoy L7 LB, Redis + ARQ async worker pool, PostgreSQL 16 + PgBouncer + MinIO S3 `docker-compose.prod.yml` |
| **Future Multi-Language** | Deferred | Upfront Source → Target selector (`Arabic RTL`, `Spanish`, `Polish`, Top 20 languages) |

### 4.2 Functional & Non-Functional Requirements

- **FR-01:** Hardened upload for JPEG, PNG, WebP, and PDF (`<= 20 MB`) with magic-byte check, decompression-bomb pixel guard, PDF `/JS` blocking, and EXIF GPS stripping.
- **FR-02:** German OCR (`PyMuPDF`/`pypdf` for digital PDFs; `RapidOCR`/`Tesseract deu`/`Keyvan/german-ocr-3.1` for desk photos).
- **FR-03:** Plain-English translation + one-click `.txt`, `.md`, and `.docx` downloads preserving UTF-8 characters.
- **FR-04:** Structured extraction (context summary, action points, deadlines, keywords, business problems, sender/recipient/references/amounts) with verbatim German quote verification.
- **FR-05:** Exact-format `.docx`/`.pdf` generation (Phase 4).

| NFR ID | Attribute | Target Threshold | Enforcement Mechanism |
|---|---|---|---|
| **NFR-01** | Concurrency | **1,000–2,000 concurrent users** (~400–800 req/s) | Active-active L7 LB + stateless FastAPI + PgBouncer + ARQ |
| **NFR-02** | Data Capacity | **~100 GB** (~85 GB raw scans, ~8 GB docs, ~7 GB DB) | MinIO S3 erasure coding + PostgreSQL monthly partitions |
| **NFR-03** | HTTP Latency | `< 50 ms` upload ack (`202`); `< 100 ms` metadata reads | Async worker offload + keyset cursor pagination |
| **NFR-04** | Local Dev RAM | **16 GB RAM** ceiling without OOM | `2048px` image cap, `WORKER_CONCURRENCY=1`, `OLLAMA_KEEP_ALIVE=60s` |
| **NFR-05** | Accuracy | Zero invented dates, amounts, or quotes | `temperature=0`, `null`-over-guessing, regex cross-check |
| **NFR-06** | Security / GDPR | Zero secret leaks; owner isolation; full `DELETE` purge | `SecretStr` `.env`/KMS, RLS, audit logs, object deletion |

---

## 5. High-Level Architecture, Load Balancing & Time Complexity

```mermaid
flowchart TD
    U(["User Browser / Mobile"]) -->|HTTPS| LB["L7 Load Balancer: Nginx / Envoy"]
    LB -->|Check| D1{"Rate Limit & Auth OK?"}
    D1 -->|NO| R1["Reject 429 / 401"]
    D1 -->|YES /*| FE["Next.js Frontend Pool (3-4 Replicas)"]
    D1 -->|YES /api/v1/*| API["FastAPI Stateless API Pool (4-8 Workers)"]
    FE -->|REST / SSE| API
    API -->|Validate| D2{"Magic Bytes & PDF Safe?"}
    D2 -->|FAIL| R2["Reject 400 / 413"]
    D2 -->|PASS| STORE[("MinIO S3 / Local Disk (~93 GB)")]
    D2 -->|PASS| Q["Redis Queue & SSE Pub/Sub"]
    Q -->|Pop Job| OCR["OpenCV Cleanup (2048px) + German OCR"]
    OCR --> D3{"AI Mode: Ollama vs API?"}
    D3 -->|Local| OLL["Local Ollama (qwen2.5:3b / german-ocr)"]
    D3 -->|Cloud| APILLM["Cloud API Key (Gemini / OpenAI + PII Mask)"]
    OLL --> TR["Translate to English & Extract JSON"]
    APILLM --> TR
    TR --> D4{"Quote & Date Valid?"}
    D4 -->|MISMATCH| WARN["Flag Verification Notice in UI"]
    D4 -->|PASS| EXP["English & Exact-Format Exporter"]
    EXP --> DB[("PostgreSQL 16 + PgBouncer (~7 GB)")]
    EXP --> STORE
    EXP --> END(["User Downloads English / Views Intel"])
```

### Algorithmic Time & Space Complexity Matrix

| Operation | Time Complexity | Memory Complexity | Scaling Guarantee (100 GB / 2,000 Users) |
|---|---|---|---|
| **Edge Rate Limit (Redis Lua)** | `O(1)` | `O(U_active)` (< 1 MB) | Drops burst traffic before touching FastAPI or disk |
| **Streaming Upload + SHA-256** | `O(N_bytes)` | `O(1)` (`64 KB` chunks) | Zero whole-file RAM buffering under concurrent uploads |
| **Keyset Document Pagination** | `O(log N + k)` | `O(k)` (`k <= 50`) | Composite index `(owner_id, created_at DESC, id DESC)`; no `OFFSET` |
| **Full-Text Search** | `O(m log N)` | `O(k)` | PostgreSQL `GIN` index on `tsvector` + `keywords_json` |
| **OpenCV Rescue (`2048px` Cap)** | `O(W × H)` bounded | `O(1)` (~16 MB) | Prevents 48 MP smartphone photo OOM spikes |
| **Worker Queue (`M/M/c`)** | `O(L × S) + O(T)` | `O(1)` per worker | `24–32` prod worker slots keep p95 wait `< 2s` |
| **Download Stream** | `O(N_bytes)` | `O(1)` (`64 KB` chunks) | Flat API RAM regardless of simultaneous downloads |

---

## 6. Tech Stack & Verified GitHub Open-Source Components

| Layer | Technologies | GitHub / Reference Inspiration |
|---|---|---|
| **Frontend** | Next.js 15, React 19, TypeScript `strict`, Vitest, Playwright | Decoupled REST/SSE client; Impeccable `Operate` & `Read` craft |
| **Backend API** | Python 3.12+, FastAPI, Pydantic v2, `pydantic-settings` | `rafamartinezquiles/real-time-translation` (clean modular split) |
| **Image Rescue** | OpenCV (CLAHE/deskew) + Pillow (EXIF strip, `2048px` cap) | `anzalks/loctran` (dual-pass contrast rescue) |
| **German OCR** | `RapidOCR`, `Tesseract deu`, `PyMuPDF`/`pypdf`, `Keyvan/german-ocr-3.1` | `Keyvanhardani/german-ocr`, `docling-project/docling` |
| **LLM & NLP** | Local `Ollama` (`qwen2.5:3b`) + Cloud API (`Gemini` / `OpenAI`) | `clusterzx/paperless-ai` (multi-backend routing + PII guard) |
| **Doc Export** | `python-docx` / `docxtpl` + WeasyPrint / LibreOffice | UTF-8 `.txt`, `.md`, `.docx`, and Phase 4 `.pdf` |
| **Data & Infra** | SQLite WAL (dev) → PostgreSQL 16 + PgBouncer + Redis + MinIO + Nginx | Zero-rewrite SQLAlchemy 2.0 + `StorageBackend` |

---

## 7. API Keys, Credentials, Quotas & Cost Architecture

| Provider Mode | Required Env / Key Config | Rate Limits & Quotas | Privacy & Cost Posture |
|---|---|---|---|
| **1. Local Ollama (Zero Key)** | `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL=qwen2.5:3b`, `OLLAMA_KEEP_ALIVE=60s` | Bounded by RAM/GPU only (`1` worker on 16 GB dev; `N` GPU workers in prod) | **$0 per-token cost**; 100% on-premise data residency (strict GDPR) |
| **2. Google Gemini / Vertex AI** | `LLM_PROVIDER=api`, `API_PROVIDER_TYPE=gemini`, `LLM_API_KEY`, `LLM_API_MODEL=gemini-2.5-flash` | RPM, TPM & RPD enforced **per Google Cloud Project** (shared across project keys) | Paid GCP / Vertex AI excludes customer prompts from training; IAM, VPC-SC, CMEK |
| **3. OpenAI-Compatible API** | `LLM_PROVIDER=api`, `API_PROVIDER_TYPE=openai_compatible`, `LLM_API_BASE_URL`, `LLM_API_KEY` | Org & Project-scoped keys; paid spend tiers with hard org/project budget caps | Zero data retention on API/Enterprise tiers; SOC 2 Type II; per-token billing |

- **Secret Hygiene:** Loaded solely via `pydantic-settings` `SecretStr` from `.env` or Vault/KMS; never logged or sent to React.
- **PII Guard:** `PII_REDACT_BEFORE_EXTERNAL_API=true` masks IBANs, emails, and tax IDs before external Cloud API calls; workers apply jittered exponential backoff on HTTP `429`.

---

## 8. Database & 100 GB Storage Management

- **SQLite WAL (16 GB Local Dev Only):** Uses `PRAGMA journal_mode=WAL; busy_timeout=5000;` + local disk UUID files (`LocalStorageBackend`). Never shared across multi-replica load balancers and never stores multi-MB image `BLOB`s inside SQLite.
- **PostgreSQL 16 + PgBouncer (~7 GB of 100 GB):** `transaction`-mode pooling (`2,000` app connections → `80–120` DB connections), Streaming Read Replica for list/search reads, monthly `RANGE` partitioning (`O(1)` retention pruning), `GIN` indexes, and `pgBackRest` WAL archiving.
- **MinIO Distributed S3 (~93 GB of 100 GB):** 4+ node erasure coding, `SSE-KMS` encryption, UUID keys (`tenants/{owner}/raw/{yyyy}/{mm}/{uuid}.bin`), and lifecycle TTL rules.

---

## 9. Defense-in-Depth Security Layers

1. **Edge / WAF:** TLS 1.3, HSTS, strict CORS allowlist, CSP, `O(1)` Redis rate limiting, `20 MB` body cap.
2. **Upload Firewall:** Magic bytes (`JPEG/PNG/WebP/PDF`), `MAX_IMAGE_PIXELS` bomb guard, PDF `/JS` & `/Launch` rejection, EXIF GPS stripping, ClamAV hook.
3. **AuthN & Isolation:** Argon2id passwords, HttpOnly `Secure` `SameSite=Lax` JWT cookies, `owner_id` filtering + PostgreSQL Row-Level Security (RLS).
4. **AI & XSS Defense:** `<untrusted_letter_ocr>` prompt isolation, Pydantic v2 validation, React auto-escaping.
5. **Audit & GDPR:** Immutable `audit_logs`; `DELETE /api/v1/documents/{id}` purges DB rows and object storage binaries.

---

## 10. Stage-Gated Review & Next Phases

1. **Review Stage 1 (Baseline):** Share `SCANLINGO-TDD-001` (`.docx` & `.md`) with engineering, security, and product leads.
2. **Review Stage 2 (Audit):** Validate 100 GB LB/DB/MinIO sizing, API key mode, security layers, and German → English requirements.
3. **Review Stage 3 (Sign-Off Gate):** Collect approvals in Section 1 plus sample German letters and exact Phase 4 template.
4. **Next Phases:** **Phase 4** (Exact-Format `.docx`/`.pdf` Generator) → **Phase 5** (Production LB, Auth/RBAC, Redis Workers, PostgreSQL + MinIO) → **Future Extension** (Multi-Language Top-20 + Arabic RTL).
