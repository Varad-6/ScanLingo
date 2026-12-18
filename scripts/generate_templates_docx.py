"""Generate ScanLingo's 3 customized Technical Documentation Word (.docx) templates.

Combines structure from the team's Docsie reference PDFs (System Design Document,
API Reference Guide, Integration Guide) with FDP Functional/Technical Requirements
(Accuracy & Validity, Failure Contingencies, Configurable Parameters, Acronyms)
and QuEST Simplified-English & Publishing Workflow standards.

Enforces single-language active scope (German -> English) and omits calendar deadlines/days.
"""

from __future__ import annotations

import io
import shutil
import sys
from pathlib import Path

from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.docx_theme import (  # noqa: E402
    add_body,
    add_bullet,
    add_callout,
    add_heading_1,
    add_styled_table,
    add_title_banner,
    configure_base_doc,
)
from scripts.generate_tdd_docx import render_architecture_diagram_png  # noqa: E402

DOWNLOADS_DIR = Path(r"C:\Users\Varad\Downloads")


def _add_template_metadata(
    doc: DocxDocument,
    *,
    category: str,
    doc_id: str,
    purpose: str,
) -> None:
    add_styled_table(
        doc,
        headers=("Metadata Field", "Template Value"),
        rows=(
            ("Document ID", doc_id),
            ("Category", category),
            ("Owner / Author", "[Team Lead / Architect Name]"),
            ("Version", "v1.0"),
            ("Approval Status", "Draft | In Technical Review | Approved"),
            (
                "Active Language Scope",
                "German (de) -> English (en) [Future Phase: Multi-Language Top 20 / Arabic RTL]",
            ),
            ("Purpose", purpose),
        ),
        col_widths=(2.1, 4.7),
    )


def _add_review_and_signoff(doc: DocxDocument) -> None:
    add_heading_1(doc, "Review and Signoff")
    add_callout(
        doc,
        "Publishing Workflow & Simplified English Gate",
        "All technical templates follow ScanLingo's six-stage authoring flow: "
        "Requirement Analysis -> System Designing -> Content Authoring -> Technical Review -> "
        "Editorial Proofreading (Plain-English Clarity Check) -> Release Publishing. "
        "Avoid ambiguous idioms; anchor technical metrics to verifiable measurements.",
        warn=False,
    )
    add_styled_table(
        doc,
        headers=("Reviewer Role", "Name", "Approval Status", "Review Notes"),
        rows=(
            ("System Architect / Lead", "[Assign Lead]", "Pending", "[Architecture & scale]"),
            ("Backend / AI Engineer", "[Assign Owner]", "Pending", "[Ollama / API / OCR]"),
            ("Frontend / UX Engineer", "[Assign Owner]", "Pending", "[Impeccable UI & E2E]"),
            ("Security Reviewer", "[Assign Owner]", "Pending", "[PII & upload safety]"),
        ),
        col_widths=(1.75, 1.45, 1.25, 2.35),
        center_align_cols={2},
    )


def build_system_design_template(output_path: Path) -> Path:
    """Build ScanLingo System Design Document template (Docsie + FDP + QuEST hybrid)."""
    doc = configure_base_doc(
        "ScanLingo — System Design Document Template (v1.0)",
        "SCANLINGO-SDD-TPL | Architecture, Accuracy & Contingencies",
    )
    add_title_banner(
        doc,
        "Architecture Template",
        "ScanLingo — System Design Document",
        "Customizable engineering design template for German-to-English OCR, "
        "structured letter intelligence, 100 GB storage scaling, and dual Ollama/API execution.",
    )

    add_heading_1(doc, "1. Template Metadata")
    _add_template_metadata(
        doc,
        category="Engineering / Solution Architecture",
        doc_id="SCANLINGO-SDD-TPL",
        purpose=(
            "Standardize feature, infrastructure, and accuracy design before implementation "
            "and stakeholder sign-off."
        ),
    )

    add_heading_1(doc, "2. Overview & Simplified English Standard")
    add_body(
        doc,
        "[Summarize the business problem and proposed change in 3-5 clear sentences. "
        "Following technical service documentation best practices, keep terminology consistent "
        "with ScanLingo's domain glossary and explain acronyms before first use.]",
    )
    add_bullet(
        doc,
        "Business Context: ",
        "Convert physical German correspondence (tax reminders, municipal vehicle warnings, "
        "traffic/administrative hearings) into plain-English summaries, deadlines, "
        "action points, payment details, and exact-format .docx/.pdf reports.",
    )
    add_bullet(
        doc,
        "Design Change Scope: ",
        "[Describe impacted services in backend/app/ and frontend/src/.]",
    )

    add_heading_1(doc, "3. Goals & Non-Goals")
    add_styled_table(
        doc,
        headers=("Item", "Details", "Owner", "Status"),
        rows=(
            (
                "Goal 1: Accurate German OCR",
                "Handle desk photos (fold creases, shadows, split EUR | Ct tables, umlauts).",
                "[AI Lead]",
                "In Scope",
            ),
            (
                "Goal 2: Local Ollama First",
                "Run Keyvan/german-ocr-3.1 + qwen2.5:3b in 16 GB RAM; swap to API key via .env.",
                "[Backend Lead]",
                "In Scope",
            ),
            (
                "Goal 3: Enterprise Scale Path",
                "Stateless Nginx L7 LB, ARQ Redis workers, PostgreSQL 16 + MinIO for 100 GB.",
                "[Infra Lead]",
                "In Scope",
            ),
            (
                "Non-Goal (Current Release)",
                "Multi-Language selector (Arabic RTL, Spanish, Polish, Top 20) deferred cleanly.",
                "[Product Owner]",
                "Deferred",
            ),
        ),
        col_widths=(1.55, 3.15, 1.05, 1.05),
        center_align_cols={3},
    )

    add_heading_1(doc, "4. Functional & Non-Functional Requirements")
    add_styled_table(
        doc,
        headers=("Req ID", "Requirement Description", "Acceptance Criterion"),
        rows=(
            (
                "FR-01",
                "Upload Firewall & Deduplication",
                "Magic-byte verification, <=20 MB cap, EXIF strip, PDF /JS reject, SHA-256.",
            ),
            (
                "FR-02",
                "Plain-English Translation & Reports",
                "UTF-8 .txt, .md, .docx + Exact Correspondence .docx/.pdf reports.",
            ),
            (
                "FR-03",
                "Structured Intelligence & Triage",
                "Extract ISO/relative deadlines, EUR amounts, Aktenzeichen, IBAN, portals.",
            ),
            (
                "NFR-01",
                "16 GB Workstation Constraint",
                "Sequential WORKER_CONCURRENCY=1, 2048px resize cap, OLLAMA_KEEP_ALIVE=60s.",
            ),
            (
                "NFR-02",
                "Load-Balanced Production Scale",
                "Support 1,000-2,000 concurrent users and 100 GB corpus via Postgres + MinIO.",
            ),
        ),
        col_widths=(0.85, 2.25, 3.7),
    )

    add_heading_1(doc, "5. Architecture & End-to-End Data Flow")
    add_body(
        doc,
        "The diagram below defines the boundary separation between the Next.js UI pool, "
        "FastAPI stateless REST APIs, Redis job queue, AI/OCR workers, SQLite/PostgreSQL "
        "metadata DB, and UUID-keyed binary object storage.",
    )
    png_bytes = render_architecture_diagram_png()
    diag_p = doc.add_paragraph()
    diag_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    diag_p.paragraph_format.space_after = Pt(0)
    diag_p.add_run().add_picture(io.BytesIO(png_bytes), width=Inches(6.7))

    add_heading_1(doc, "6. Data Model & 100 GB Storage Sizing")
    add_styled_table(
        doc,
        headers=("Table / Store", "Role & Key Columns", "Owner", "Status"),
        rows=(
            (
                "documents",
                "id, owner_id, mime_type, sha256_hash, storage_key; RANGE partition in prod.",
                "[DB Lead]",
                "Active",
            ),
            (
                "extractions",
                "raw_german_text, simple_english_text, deadlines_json, parties_json, warnings.",
                "[AI Lead]",
                "Active",
            ),
            (
                "generated_files",
                "Exact-format .docx/.pdf storage_key + template_version via document_id FK.",
                "[Backend Lead]",
                "Phase 4",
            ),
            (
                "audit_logs & Objects",
                "Immutable action log (~7 GB DB); raw + exported binaries in MinIO (~93 GB).",
                "[Infra Lead]",
                "Active",
            ),
        ),
        col_widths=(1.35, 3.4, 1.05, 1.0),
        center_align_cols={3},
    )

    add_heading_1(doc, "7. Accuracy, Validity & Failure Contingencies")
    add_styled_table(
        doc,
        headers=("Risk / Failure Scenario", "Accuracy Guardrail or Contingency", "Verification"),
        rows=(
            (
                "Split EUR | Ct Table Columns",
                "Normalize two-column currency integers (940 | 50 -> 940,50 EUR).",
                "pytest currency suite",
            ),
            (
                "Relative German Deadlines",
                "Capture 'innerhalb einer Woche' verbatim alongside DD.MM.YYYY dates.",
                "pytest letter fixtures",
            ),
            (
                "LLM Date or Quote Mismatch",
                "Cross-check ISO dates & source quotes; emit UI verification notice.",
                "Deterministic guard",
            ),
            (
                "Local Ollama Unreachable",
                "Enforce keep_alive=60s, return HTTP 503 hint, or failover to API in auto.",
                "Fallback test",
            ),
        ),
        col_widths=(1.75, 3.35, 1.7),
    )

    add_heading_1(doc, "8. Security, Deployment & Monitoring")
    add_bullet(
        doc,
        "Defense in Depth: ",
        "Edge TLS 1.3 + rate limits, Upload Firewall, PII redaction before external APIs, "
        "<untrusted_letter_ocr> delimiters, and GDPR cascade delete.",
    )
    add_bullet(
        doc,
        "Observability & Readiness: ",
        "Monitor /api/v1/ready health status, OCR confidence distributions, LLM fallback counts, "
        "and PostgreSQL/MinIO disk capacity.",
    )

    _add_review_and_signoff(doc)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


def build_api_reference_template(output_path: Path) -> Path:
    """Build ScanLingo API Reference Guide template (Docsie template.pdf + FDP standards)."""
    doc = configure_base_doc(
        "ScanLingo — API Reference Guide Template (v1.0)",
        "SCANLINGO-API-TPL | REST Contracts, Errors & Rate Limits",
    )
    add_title_banner(
        doc,
        "API Specification Template",
        "ScanLingo — API Reference Guide",
        "Typed FastAPI HTTP/REST contract guide for external integrations, frontend clients, "
        "and QA contract verification (German -> English).",
    )

    add_heading_1(doc, "1. Template Metadata")
    _add_template_metadata(
        doc,
        category="Backend / HTTP REST Contracts",
        doc_id="SCANLINGO-API-TPL",
        purpose="Document versioned /api/v1/ endpoints, schemas, error codes, and quotas.",
    )

    add_heading_1(doc, "2. Overview & Versioning")
    add_body(
        doc,
        "ScanLingo exposes a strict HTTP/REST JSON API via FastAPI. The React/Next.js UI calls "
        "these endpoints exclusively. Breaking contract changes increment /api/v2/.",
    )
    add_styled_table(
        doc,
        headers=("Item", "Details", "Owner", "Status"),
        rows=(
            ("Base URL (Local Dev)", "http://127.0.0.1:8000/api/v1", "[Backend Lead]", "Active"),
            (
                "Base URL (Prod LB)",
                "https://api.scanlingo.example/api/v1",
                "[Infra Lead]",
                "Planned",
            ),
            (
                "OpenAPI Spec",
                "/openapi.json (Pydantic v2 strict contracts)",
                "[Backend Lead]",
                "Active",
            ),
        ),
        col_widths=(1.7, 3.0, 1.1, 1.0),
        center_align_cols={3},
    )

    add_heading_1(doc, "3. Authentication & Security Headers")
    add_callout(
        doc,
        "Zero Secret Exposure Rule",
        "LLM API keys live strictly in server-side .env (pydantic-settings SecretStr). "
        "Clients authenticate via HttpOnly session cookies or Bearer tokens in production; "
        "vendor AI keys are never accepted from browser requests or logged.",
        warn=True,
    )

    add_heading_1(doc, "4. Core Endpoints Specification")
    add_styled_table(
        doc,
        headers=("Method & Path", "Purpose", "Request / Query Params", "Success Response"),
        rows=(
            (
                "GET /api/v1/ready",
                "Health & runtime check",
                "None",
                "200 ReadinessResponse (DB, Storage, OCR/LLM status)",
            ),
            (
                "POST /api/v1/documents",
                "Upload German scan",
                "Multipart file (PNG/JPEG/WebP/PDF <=20 MB)",
                "201 DocumentResponse (UPLOADED, SHA-256)",
            ),
            (
                "GET /api/v1/documents",
                "Cursor pagination",
                "limit (1-50), cursor (ts|id)",
                "200 DocumentListResponse O(log N + k)",
            ),
            (
                "POST /api/v1/documents/{id}/process",
                "OCR + Translation + Triage",
                "Optional JSON {llm_mode, ocr_engine}",
                "200 DocumentResponse (READY + extraction)",
            ),
            (
                "GET /api/v1/documents/{id}/download",
                "English & Exact Reports",
                "format: english_txt|md|docx|exact_report_docx|pdf",
                "200 binary stream + Content-Disposition",
            ),
            (
                "DELETE /api/v1/documents/{id}",
                "GDPR full purge",
                "Path id",
                "204 No Content (DB + storage cascade)",
            ),
        ),
        col_widths=(1.85, 1.35, 1.8, 1.8),
    )

    add_heading_1(doc, "5. Error Handling & Standard Schema")
    add_body(
        doc,
        "Every error returns JSON matching ErrorResponse {detail, code, timestamp} — raw Python "
        "tracebacks are never exposed.",
    )
    add_styled_table(
        doc,
        headers=("HTTP Code", "Error Code Example", "Meaning & Recovery"),
        rows=(
            ("400", "UNSUPPORTED_MEDIA_TYPE", "Reject spoofed magic bytes or PDF /JavaScript."),
            ("404", "HTTP_404", "Document ID not found or outside caller tenant scope."),
            ("409", "HTTP_409", "Document not yet processed; call /process before /download."),
            ("413", "PAYLOAD_TOO_LARGE", "Upload exceeds 20 MB cap or 40M pixel safety bound."),
            ("502 / 503", "HTTP_502 / HTTP_503", "OCR failure or Ollama/Cloud API unreachable."),
        ),
        col_widths=(0.9, 2.25, 3.65),
    )

    add_heading_1(doc, "6. Rate Limits, Quotas & Client Examples")
    add_body(
        doc,
        "Production edge enforces O(1) Redis sliding-window limits (60 uploads/min per tenant). "
        "When switching from Local Ollama ($0 cost) to Cloud API (LLM_PROVIDER=api), "
        "PII redaction masks IBANs, emails, PINs, and tax IDs automatically.",
    )
    add_callout(
        doc,
        "PowerShell Quickstart Example",
        "Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/ready | ConvertTo-Json -Depth 4",
        warn=False,
    )

    _add_review_and_signoff(doc)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


def build_integration_template(output_path: Path) -> Path:
    """Build ScanLingo Integration Guide template (Docsie template (1).pdf + FDP Params)."""
    doc = configure_base_doc(
        "ScanLingo — Integration Guide Template (v1.0)",
        "SCANLINGO-INT-TPL | Ollama Setup, API Key Swap & Troubleshooting",
    )
    add_title_banner(
        doc,
        "Integration Playbook Template",
        "ScanLingo — Integration Guide",
        "Step-by-step setup guide for local Ollama inference (16 GB RAM), optional Cloud API "
        "failover, frontend REST binding, and troubleshooting.",
    )

    add_heading_1(doc, "1. Template Metadata")
    _add_template_metadata(
        doc,
        category="Integration / Operations",
        doc_id="SCANLINGO-INT-TPL",
        purpose="Guide developers integrating Ollama, Cloud APIs, or HTTP REST clients safely.",
    )

    add_heading_1(doc, "2. Prerequisites & Workstation Equipment")
    add_styled_table(
        doc,
        headers=("Component", "Local Dev Baseline (16 GB RAM)", "Production Cluster Baseline"),
        rows=(
            (
                "Python Backend",
                "Python 3.11+ inside backend/.venv",
                "Uvicorn/Gunicorn 4-8 replicas",
            ),
            (
                "Frontend Web UI",
                "Node.js 20+ (frontend/ Next.js 15)",
                "3-4 Next.js replicas via LB",
            ),
            (
                "OCR + VLM Engine",
                "Ollama Keyvan/german-ocr-3.1 (+ pypdf)",
                "GPU/CPU OCR workers (N concurrency)",
            ),
            (
                "Text / JSON LLM",
                "Ollama qwen2.5:3b (keep_alive=60s)",
                "Dedicated GPU Ollama or Cloud API key",
            ),
        ),
        col_widths=(1.55, 2.55, 2.7),
    )

    add_heading_1(doc, "3. Configuration & Environment Parameters (.env)")
    add_styled_table(
        doc,
        headers=("Env Variable", "Local Ollama Value", "Cloud API Swap Value"),
        rows=(
            ("OCR_ENGINE", "german_ocr_vlm (or auto)", "rapidocr / tesseract / german_ocr_vlm"),
            ("LLM_PROVIDER", "ollama (zero egress)", "api (or auto for local-first failover)"),
            ("OLLAMA_MODEL / VLM", "qwen2.5:3b / Keyvan/german-ocr-3.1", "Standby local fallback"),
            ("API_PROVIDER_TYPE", "openai_compatible", "gemini or openai_compatible"),
            ("LLM_API_KEY", "(empty)", "<secret-key> in .env / Vault only"),
            ("PII_REDACT_EXTERNAL", "true", "true (masks IBAN/email/PIN/Steuernr)"),
            ("WORKER_CONCURRENCY", "1 (protects 16 GB RAM)", "4-8 per node"),
        ),
        col_widths=(2.15, 2.3, 2.35),
    )

    add_heading_1(doc, "4. Integration Steps")
    add_bullet(
        doc,
        "Step 1 — Pull Local Ollama Models: ",
        "Run ollama pull qwen2.5:3b and ollama pull Keyvan/german-ocr-3.1; verify via ollama list.",
    )
    add_bullet(
        doc,
        "Step 2 — Configure backend/.env: ",
        "Copy backend/.env.example to backend/.env and confirm /api/v1/ready returns status=ready.",
    )
    add_bullet(
        doc,
        "Step 3 — Upload & Process Correspondence: ",
        "Upload photo via UI or POST /api/v1/documents, run /process, review extracted fields.",
    )
    add_bullet(
        doc,
        "Step 4 — Download Exact Report & Purge: ",
        "Download exact_report_docx or exact_report_pdf; verify GDPR purge on DELETE.",
    )

    add_heading_1(doc, "5. Testing & Troubleshooting Matrix")
    add_styled_table(
        doc,
        headers=("Symptom", "Probable Cause", "Verified Fix"),
        rows=(
            (
                "HTTP 503 on /process",
                "Ollama stopped or model missing",
                "Run ollama serve & ollama pull qwen2.5:3b.",
            ),
            (
                "RAM spike on large scans",
                "Concurrent OCR + LLM load",
                "Keep WORKER_CONCURRENCY=1, OLLAMA_KEEP_ALIVE=60s.",
            ),
            (
                "Split EUR | Ct warning",
                "Tax table columns (e.g. 940 | 50)",
                "Verify normalized EUR amount in notice box.",
            ),
            (
                "HTTP 400 on upload",
                "Spoofed MIME or PDF /JavaScript",
                "Re-export clean JPEG/PNG/PDF and retry.",
            ),
        ),
        col_widths=(1.75, 2.15, 2.9),
    )

    _add_review_and_signoff(doc)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


def build_all_templates(
    out_dir: Path | None = None, *, sync_to_downloads: bool = False
) -> list[Path]:
    """Generate all 3 customized ScanLingo Technical Documentation .docx templates."""
    target_dir = out_dir or (ROOT_DIR / "docs" / "templates")
    outputs = [
        build_system_design_template(target_dir / "ScanLingo_System_Design_Document_Template.docx"),
        build_api_reference_template(target_dir / "ScanLingo_API_Reference_Guide_Template.docx"),
        build_integration_template(target_dir / "ScanLingo_Integration_Guide_Template.docx"),
    ]
    if sync_to_downloads and DOWNLOADS_DIR.is_dir():
        dl_bundle = DOWNLOADS_DIR / "ScanLingo_Templates"
        dl_bundle.mkdir(parents=True, exist_ok=True)
        for path in outputs:
            shutil.copy2(path, dl_bundle / path.name)
    return outputs


if __name__ == "__main__":
    copy_downloads = "--copy-downloads" in sys.argv
    generated = build_all_templates(sync_to_downloads=copy_downloads)
    for item in generated:
        print(f"Generated {item} ({item.stat().st_size} bytes)")
