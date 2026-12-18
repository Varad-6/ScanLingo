# ScanLingo — Enterprise Solution Architecture (100 GB / 1,000–2,000 Concurrent Users)

**Document Role:** Senior Solution & Systems Architecture Blueprint  
**Target Scale:** **~100 GB active data**, **1,000–2,000 concurrent users**  
**Domain:** German Physical/Digital Letter OCR → Simple English Translation → Structured Intelligence Extraction → Exact-Format Document Generation  
**Stack:** Python 3.12+ (FastAPI) · React / Next.js (TypeScript) · Open-Source OCR (`RapidOCR` / `PaddleOCR` / `Surya` / `Tesseract deu` / `Keyvanhardani/german-ocr`) · Dual LLM (`Ollama` Local + `API Key` Cloud) · SQLite WAL (16 GB Local Dev) → PostgreSQL 16 + PgBouncer + MinIO S3 (Production Scale)

---

## 1. Executive Summary & Workload Sizing (100 GB / 2,000 Concurrent Users)

| Metric | Sizing Assumption | Engineering Implication |
| :--- | :--- | :--- |
| **Concurrent Users** | 1,000–2,000 active sessions | ~150–400 req/s steady state; ~800 req/s burst (polling/SSE + reads + uploads) |
| **Upload Arrival Rate** | ~5–15% uploading simultaneously | ~10–30 concurrent multipart uploads/sec (~1.5 MB avg compressed letter photo) |
| **Total Stored Data** | ~100 GB | ~85 GB raw scans/PDFs + ~8 GB generated `.docx`/`.pdf` + ~4 GB DB/JSONB/indexes + ~3 GB WAL/logs |
| **Document Count** | ~50,000–80,000 letters (~1.5 MB/letter) | Keyset cursor pagination mandatory; `OFFSET` queries banned |
| **Local Dev Profile** | 16 GB RAM workstation | `WORKER_CONCURRENCY=1`, `2048px` image cap, `OLLAMA_KEEP_ALIVE=60s`, SQLite WAL |

> **Architectural Rule:** HTTP request threads **never** execute OpenCV preprocessing, OCR, LLM inference, or DOCX/PDF rendering synchronously. Every upload returns `202 Accepted` in **< 50 ms (`O(1)` worker handoff)** while heavy inference runs asynchronously on autoscaled worker pools.

---

## 2. High-Level Production Topology

```mermaid
flowchart TD
    Users["1,000–2,000 Concurrent Users (Web & Mobile Camera)"] -->|HTTPS TLS 1.3| DNS["Anycast DNS / CDN (Static Assets & DDoS Shield)"]
    DNS --> LB["L7 Load Balancer Pair (HAProxy / Nginx / Envoy Active-Active)"]

    subgraph SecurityEdge["Edge Security & Traffic Shaping"]
        LB --> WAF["WAF + Token-Bucket Rate Limiter (Redis O(1)) + 20 MB Cap"]
    end

    WAF -->|"Static & SSR (/*)"| FE["Next.js Frontend Pool (3–4 Stateless Replicas)"]
    WAF -->|"REST & SSE (/api/v1/*)"| API["FastAPI Stateless API Pool (4–8 Uvicorn/Gunicorn Workers)"]

    FE -->|"HTTP REST / SSE only"| WAF

    subgraph AsyncProcessing["Async Queue & Accuracy Pipeline"]
        API -->|"XADD / LPUSH O(1)"| Redis["Redis Cluster (Queue + Rate Limit + SSE Pub/Sub)"]
        Redis --> Workers["OCR & AI Worker Pool (CPU OCR + GPU/API LLM Workers)"]
        Workers --> Preproc["OpenCV Rescue (Auto-Orient, Deskew, Contrast, 2048px Cap)"]
        Preproc --> OCR["German OCR Ensemble (RapidOCR / Surya / German-OCR VLM)"]
        OCR --> LLM["Dual LLM Router (Local Ollama / Cloud API Key)"]
        LLM --> Validator["Deterministic German Validator (DD.MM.YYYY, EUR, Quotes)"]
        Validator --> DocGen["Exact-Format Renderer (docxtpl / WeasyPrint)"]
    end

    subgraph DataAndStorage["Database & 100 GB Storage Management"]
        API -->|"PgBouncer Transaction Pool"| PG_P["PostgreSQL 16 Primary (Partitioned Tables + GIN/B-Tree)"]
        PG_P -->|Streaming Replication| PG_R["PostgreSQL Read Replica (List, Search, Analytics)"]
        Workers -->|"PgBouncer"| PG_P
        API -->|"Pre-Signed / Streamed UUID Keys"| MinIO["MinIO Distributed S3 Cluster (Erasure Coded, SSE-KMS)"]
        Workers --> MinIO
    end
```

---

## 3. Load Balancing & Algorithmic Time Complexity

### 3.1 Load Balancer Design (1,000–2,000 Concurrent Users)
- **Topology:** Active-active pair of L7 reverse proxies (**Nginx / Envoy / HAProxy**) behind keepalived/cloud ALB.
- **Routing Strategy:**
  - **Stateless API (`/api/v1/*` except SSE):** `least_conn` (`O(1)` with min-heap/EWMA) so slow uploads don't pile onto one replica.
  - **SSE Progress Streams (`/api/v1/documents/{id}/events`):** No sticky-session pinning required! Any FastAPI replica subscribes to **Redis Pub/Sub** channel `doc:events:{doc_id}`. If a replica restarts, the browser `EventSource` reconnects with `Last-Event-ID` cleanly.
  - **Keep-Alive & Timeouts:** Upstream keep-alive pool (`keepalive 128`), `client_max_body_size 20m`, separate timeouts (`10s` for metadata API, `60s` for upload ingest, `300s` idle read for SSE).
  - **Health & Shedding:** Load balancer probes `GET /api/v1/health` (liveness) and `GET /api/v1/ready` (Postgres + Redis + MinIO check). Circuit breaker sheds non-critical reads with `503 Retry-After` if DB pool saturation > 90%.

### 3.2 End-to-End Time & Space Complexity Matrix

| Operation | Time Complexity | Memory / Space Complexity | Engineering Guarantee |
| :--- | :--- | :--- | :--- |
| **Upload Ingest + Magic Bytes + SHA-256** | `O(N_bytes)` single-pass streaming | `O(1)` (`64 KB` chunk buffer) | Never buffers 20 MB uploads wholly in Python heap |
| **Rate Limiter (Sliding Window / Token Bucket)** | `O(1)` per request (Redis Lua script) | `O(U_active)` (~2,000 keys < 1 MB) | Prevents upload floods before touching disk/DB |
| **Document List & History Query** | `O(log N + k)` via Keyset Cursor | `O(k)` (`k = page_size <= 50`) | Uses `(owner_id, created_at DESC, id DESC)` composite index; **no `OFFSET`** |
| **Full-Text Search (German + English + Keywords)** | `O(m log N)` (PostgreSQL GIN `tsvector`) | `O(k)` | Fast search across 80k+ letters without sequential scan |
| **OpenCV Image Rescue** | `O(W * H)` bounded by `2048 x 2048` | `O(1)` bounded (~16 MB RGBA buffer) | Prevents 48 MP phone photo OOM spikes |
| **German OCR Inference** | `O(L * S)` (detected text lines * line length) | `O(1)` per worker (model pinned once) | Executed off HTTP loop in ARQ/Celery workers |
| **LLM Translation & JSON Extraction** | `O(T_in + T_out)` (bounded max tokens) | Local Ollama (~3–4 GB Q4) or Cloud `0` RAM | `temperature=0`, chunked if >4 pages, strict Pydantic parse |
| **Download / Export Stream** | `O(N_bytes)` chunked stream / S3 pre-signed URL | `O(1)` (`64 KB` chunks) | Zero API memory spike during concurrent downloads |

### 3.3 Worker Queue Scaling Math (`M/M/c`)
- Suppose 2,000 active users produce **4 uploads/sec peak** (14,400 letters/hour peak), and average end-to-end OCR + LLM time is **4.0 seconds/letter**:
  - Minimum workers needed to stay stable (`ρ < 1`): `c > λ * S = 4 * 4 = 16` concurrent worker slots.
  - Provision **24–32 worker slots** (`ρ ≈ 0.50–0.66`) so p95 queue wait stays **< 2 seconds** under burst!
  - On **16 GB local dev**, `WORKER_CONCURRENCY=1` serializes jobs cleanly to avoid OOM.

---

## 4. Database & 100 GB Storage Management

### 4.1 Why SQLite Is Dev/Single-Node Only (and How We Migrate Seamlessly)
- **Single-node / 16 GB Local Dev:** SQLite in `WAL` mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000`) handles local single-user and small-team dev reliably.
- **2,000 Concurrent Users / 100 GB Production:** Multiple FastAPI replicas behind a Load Balancer **cannot** share a SQLite file without lock contention/corruption, and storing 90+ GB of image `BLOB`s in SQLite ruins vacuuming, backups, and memory.
- **Zero-Rewrite Compatibility:** All persistence uses **SQLAlchemy 2.0 + Alembic** and a **`StorageBackend`** interface:
  - Dev: `DATABASE_URL=sqlite:///./data/scanlingo.db` + `STORAGE_BACKEND=local`
  - Prod: `DATABASE_URL=postgresql+psycopg://...` (via PgBouncer) + `STORAGE_BACKEND=s3` (MinIO)

### 4.2 100 GB Storage & Database Layout
1. **Object Storage (~93 GB of the 100 GB — MinIO Distributed 4+ node Erasure Coding):**
   - Bucket layout: `tenants/{owner_id}/raw/{yyyy}/{mm}/{doc_uuid}.bin` and `tenants/{owner_id}/exports/{doc_uuid}/{format}.{ext}`.
   - Server-side encryption (`SSE-KMS` / AES-256-GCM), immutable raw originals, lifecycle rules to auto-expire guest/temporary uploads after `N` days.
2. **PostgreSQL 16 (~7 GB of the 100 GB):**
   - **Connection Pooling:** **PgBouncer** in `transaction` mode multiplexes 2,000 app/API connections down to `80–120` physical PostgreSQL backend connections.
   - **Read/Write Split:** `POST/PATCH/DELETE` and worker status writes -> Primary; `GET /documents` list, search, and dashboard stats -> Streaming Read Replica.
   - **Partitioning & Indexing:**
     - `audit_logs` and `documents` partitioned monthly (`PARTITION BY RANGE (created_at)`) so old-retention drops are `O(1)` (`DROP TABLE partition`) without `VACUUM` bloat.
     - Composite B-Tree index `(owner_id, created_at DESC, id DESC)` for keyset pagination.
     - `GIN` index on `keywords_json` (`jsonb_path_ops`) and generated `tsvector` (`german` + `english` configs) for instant search.
   - **Backup & DR:** `pgBackRest` continuous WAL archiving + daily incremental backups (RPO < 5 min, RTO < 15 min) + MinIO bucket replication.

---

## 5. Accuracy (`acc`) Engineering Pipeline

German business and official letters (Finanzamt, Krankenkasse, contracts, invoices) fail when treated like generic English text. ScanLingo enforces a **4-stage accuracy gate**:

1. **Stage 1 — OpenCV Geometric & Contrast Rescue:**
   - EXIF orientation fix before stripping metadata; `2048px` max dimension cap.
   - Automatic deskew / perspective warp + dual-pass adaptive illumination normalization (`CLAHE` / Otsu thresholding) to rescue uneven desk lighting and shadows.
2. **Stage 2 — German-Aware OCR Engine + Fallback:**
   - **Digital PDFs:** `PyMuPDF` (`fitz`) direct text extraction when embedded text layer is valid (near-100% accuracy, zero OCR noise).
   - **Photos / Scanned PDFs:** `RapidOCR` / `PaddleOCR` (`de`/Latin) or `Surya` (layout + reading order), with automatic escalation to `Keyvanhardani/german-ocr` (`german-ocr-3.1` VLM) or `Tesseract deu` if character confidence < threshold.
3. **Stage 3 — Anti-Hallucination LLM Contract:**
   - `temperature=0.0`, strict JSON schema mode, explicit system instruction: *"Return `null` when a field is not explicitly present in the letter; never guess dates, IBANs, or amounts."*
   - Every extracted `business_problem`, `action_point`, and `deadline` must include a verbatim `source_quote_de` substring from the German OCR text.
4. **Stage 4 — Deterministic Cross-Validation (Python):**
   - Parses German dates (`31.12.2026`, `15. Januar 2027`) -> normalized ISO-8601 (`2026-12-31`), flagging mismatches against LLM output.
   - Normalizes German currency (`1.250,00 EUR` / `1.250,00 €` vs English `1,250.00`).
   - Computes and displays `ocr_confidence` + validation warnings in the UI so users visually verify urgent deadlines.

---

## 6. Defense-in-Depth Security Architecture

| Layer | Threat Mitigated | Concrete Control |
| :--- | :--- | :--- |
| **1. Edge / LB** | DDoS, Slowloris, brute force | TLS 1.3 only, HSTS, strict CORS allowlist, Redis `O(1)` rate limit (e.g., 10 uploads/min/user, 60 reads/min), `20 MB` body cap |
| **2. Upload Firewall** | Polyglot files, zip/image bombs, malware, GPS leaks | Magic-byte inspection (`JPEG`, `PNG`, `WebP`, `PDF` only), `PIL.Image.MAX_IMAGE_PIXELS` bomb guard, PDF `/JS` & `/Launch` active-script check, EXIF strip, optional ClamAV scan, random UUID storage keys |
| **3. Identity & Tenant Isolation** | Unauthorized access, IDOR | Argon2id password hashing, HttpOnly `Secure` `SameSite=Lax` JWT/sessions, mandatory `owner_id` scoping on every DB query + Postgres Row-Level Security (RLS) in prod, revocable expiring share tokens |
| **4. Prompt Injection & XSS** | Malicious text printed inside a letter hijacking LLM or browser | OCR text wrapped in untrusted XML delimiters (`<untrusted_letter_ocr>...</untrusted_letter_ocr>`), strict Pydantic v2 output validation, React auto-escaping (zero `dangerouslySetInnerHTML`), strict CSP |
| **5. Secrets & Privacy (GDPR)** | Key leaks, PII exposure to third-party APIs | All secrets via `pydantic-settings` from `.env`/Vault only; zero secrets in logs or UI; optional **PII Masker** (IBAN/Steuernummer masking) before outbound Cloud API calls; full GDPR delete (`DELETE /documents/{id}` purges DB + Object Storage + audit tombstone) |
