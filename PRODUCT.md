# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Python (FastAPI + SQLAlchemy 2.0 + SQLite WAL / PostgreSQL-ready) + React / Next.js (TypeScript strict)

## Users

Operations staff, founders, expats, and administrative teams receiving physical or PDF German business and official letters (Finanzamt, Krankenkasse, insurers, suppliers, contracts) who need fast, accurate plain-English clarity, extracted deadlines/actions, and formatted output documents without leaking sensitive correspondence.

## Product Purpose

Turn mobile photos and scans of German letters into plain-English translations (with one-click English download), verified action points, deadlines, keywords, business problems, and exact-format summary documents.

## Positioning

German-first correspondence triage built for accuracy and privacy: dual-mode local Ollama (privacy-first, 16 GB RAM-safe) or API-key LLM, anti-hallucination `null`-over-guessing with verbatim German source-quote anchoring, and deterministic German date/EUR verification.

## Operating Context

Desk triage on desktop browsers and mobile camera capture under normal office or home lighting. Users inspect a letter scan side-by-side with its English translation, verify deadlines and action items, and download deliverables.

## Capabilities and Constraints

- Accepted uploads: JPEG, PNG, WebP, PDF (max 20 MB, magic-byte checked, EXIF stripped).
- Local 16 GB RAM mode: sequential processing (`WORKER_CONCURRENCY=1`), 2048px image cap, lazy OCR/Ollama loading.
- Scale-ready repository and storage abstractions (SQLite WAL + local disk in dev; PostgreSQL + MinIO + Redis + Nginx LB in production).
- Exact-format document export (Phase 4) pending user-supplied sample German letters and template format.

## Product Principles

1. **Accuracy over guesswork**: Never invent deadlines, reference IDs, or amounts; anchor every extracted insight to its exact German phrase.
2. **Operate-mode clarity**: The tool recedes behind the letter; side-by-side reading, clear status, and scannable action lists outrank ornament.
3. **Privacy by default**: Local OCR and Ollama support keep sensitive German mail off external servers unless API mode is explicitly configured.
4. **Zero silent failures**: Blurry scans, low OCR confidence, and missing fields surface clearly with recovery actions.
