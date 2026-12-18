"""Document and extraction Pydantic v2 schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DocumentStatus = Literal[
    "UPLOADED",
    "PREPROCESSING",
    "OCR_DONE",
    "TRANSLATED",
    "READY",
    "FAILED",
]


class BusinessProblem(BaseModel):
    """Identified business or compliance risk from a German letter."""

    issue: str
    severity: Literal["low", "medium", "high"] = "medium"
    consequence: str | None = None
    source_quote_de: str | None = None
    line_range: str | None = None


class ActionPoint(BaseModel):
    """Concrete next step with optional mutually-exclusive alternatives & constraints."""

    action: str
    title: str | None = None
    alternatives: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    deadline_ref: str | None = None
    owner_hint: str | None = None
    priority: Literal["low", "medium", "high"] = "medium"
    provenance: Literal["from_letter", "suggested"] = "from_letter"
    source_quote_de: str | None = None
    source_line_ids: list[str] = Field(default_factory=list)


class DeadlineItem(BaseModel):
    """Extracted deadline or key date anchored to German source text."""

    description: str
    iso_date: str | None = None
    raw_german_date: str | None = None
    is_urgent: bool = False
    is_relative: bool = False
    is_estimated: bool = False
    is_overdue: bool = False
    days_overdue: int | None = None
    inclusive: bool | None = None
    role: str | None = None
    line_id: str | None = None


class LabeledPhone(BaseModel):
    """Role-labeled and German/E.164-normalized phone or fax number."""

    role: Literal[
        "contact_phone",
        "direct_line",
        "case_officer",
        "switchboard",
        "fax_case_officer",
        "fax_central",
        "fax",
        "unknown",
        "general",
    ] = "unknown"
    label: str
    raw: str
    normalized: str
    line_id: str | None = None


class VehicleDetails(BaseModel):
    """Deterministic vehicle registration metadata extracted from German notices."""

    make: str | None = None
    vehicle_type: str | None = None
    vehicle_class: str | None = None
    plate: str | None = None


class OcrCorrection(BaseModel):
    """Transparent record of a single deterministic Stage-4/domain OCR repair."""

    original: str
    corrected: str
    reason: str
    confidence: float = 1.0
    line_id: str | None = None


class PortalCredential(BaseModel):
    """Official response portal URL and masked login credentials."""

    url: str
    login: str | None = None
    pin_masked: str | None = None


class KeywordItem(BaseModel):
    """Key German/English domain term found in the letter."""

    term_de: str
    term_en: str
    category: str = "general"


class LineBBox(BaseModel):
    """Source OCR bounding box stored for UI click-to-highlight overlay."""

    line_id: str
    page: int = 1
    polygon: list[list[float]] = Field(default_factory=list)
    text: str = ""


class ConditionItem(BaseModel):
    """Conditional obligation extracted verbatim from the letter (`If ... -> Then ...`)."""

    if_condition: str
    then_outcome: str
    source_line_ids: list[str] = Field(default_factory=list)
    source_quote_de: str | None = None


class FormFieldItem(BaseModel):
    """Structured form field with value, checkbox state, and handwriting flag."""

    label: str
    value: str | None = None
    checked: bool | None = None
    handwritten: bool = False
    line_id: str | None = None


class QRPaymentItem(BaseModel):
    """Decoded EPC GiroCode payment QR or response-portal QR metadata."""

    qr_type: Literal["epc_girocode", "url", "other"] = "other"
    raw_payload: str = ""
    creditor_name: str | None = None
    iban_masked: str | None = None
    bic: str | None = None
    amount_eur: float | None = None
    reference: str | None = None
    matches_ocr_iban: bool | None = None
    matches_ocr_amount: bool | None = None
    url: str | None = None
    unverified_link: bool = False


class StageExecutionItem(BaseModel):
    """Per-stage execution telemetry recorded during pipeline run."""

    stage: str
    engine: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    escalated: bool = False
    escalation_reason: str | None = None
    cached: bool = False


class ProcessingDetails(BaseModel):
    """Summary of engines, escalations, token spend, and budget caps for one document."""

    mode: str = "hybrid"
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    budget_exceeded: bool = False
    stages: list[StageExecutionItem] = Field(default_factory=list)


class SentPayloadResponse(BaseModel):
    """P2 audit viewer response showing strictly masked outbound cloud payloads & crops."""

    document_id: str
    calls: list[dict[str, object]] = Field(default_factory=list)
    total_tokens: int = 0
    total_cost_usd: float = 0.0


class PartyMetadata(BaseModel):
    """Sender, recipient, reference numbers, portals, payment breakdown & metadata."""

    sender: str | None = None
    office: str | None = None
    office_address: str | None = None
    recipient: str | None = None
    recipient_address: str | None = None
    contact_person: str | None = None
    opening_hours: str | None = None
    letter_date_iso: str | None = None
    doc_type: str = "other"
    doc_label: str = ""
    secondary_types: list[str] = Field(default_factory=list)
    urgency_level: Literal["none", "info", "normal", "soon", "urgent", "overdue"] = "normal"
    urgency_reasons: list[str] = Field(default_factory=list)
    pipeline_level: Literal["L0_OCR", "L1_DETERMINISTIC", "L2_LLM"] = "L1_DETERMINISTIC"
    consult_hint: str = ""
    reference_numbers: list[str] = Field(default_factory=list)
    payment_reference: str | None = None
    creditor_id: str | None = None
    vehicle_plates: list[str] = Field(default_factory=list)
    vehicle_details: VehicleDetails | None = None
    monetary_amounts: list[str] = Field(default_factory=list)
    amount_due_eur: float | None = None
    refund_amount_eur: float | None = None
    money_direction: Literal["pay", "receive", "info"] = "pay"
    payment_breakdown: dict[str, str] = Field(default_factory=dict)
    bank_account_holder: str | None = None
    iban_masked: list[str] = Field(default_factory=list)
    bic_codes: list[str] = Field(default_factory=list)
    bank_names: list[str] = Field(default_factory=list)
    portals: list[PortalCredential] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    labeled_phones: list[LabeledPhone] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    requested_documents: list[str] = Field(default_factory=list)
    requested_documents_by_option: dict[str, list[str]] = Field(default_factory=dict)
    other_references: list[dict[str, str]] = Field(default_factory=list)
    opening_hours_incomplete: bool = False
    opening_hours_notice: str | None = None
    low_confidence_summary: str | None = None
    low_confidence_line_ids: list[str] = Field(default_factory=list)
    enclosures_mentioned: list[str] = Field(default_factory=list)
    your_options: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    rights_and_appeal: str | None = None
    things_not_in_scan: list[str] = Field(default_factory=list)
    overdue_banner: str | None = None
    ocr_corrected_fields: list[str] = Field(default_factory=list)
    questions_to_ask: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    line_bboxes: list[LineBBox] = Field(default_factory=list)
    source_language: str = "de"
    machine_translated_source: bool = False
    detected_languages_per_page: dict[int, str] = Field(default_factory=dict)
    orientation_angle: int = 0
    cutoff_edges: list[str] = Field(default_factory=list)
    handwriting_detected: bool = False
    evidence_photo_present: bool = False
    no_action_required: bool = False
    no_action_reason: str | None = None
    conditions: list[ConditionItem] = Field(default_factory=list)
    form_fields: list[FormFieldItem] = Field(default_factory=list)
    qr_payments: list[QRPaymentItem] = Field(default_factory=list)
    duplicate_of_doc_id: str | None = None
    model_read_fields: list[str] = Field(default_factory=list)
    vision_requires_confirmation: bool = False
    vision_preview_b64: str | None = None
    processing_details: ProcessingDetails | None = None
    case_thread_id: str | None = None


class LetterIntelligence(BaseModel):
    """Complete structured extraction contract (Phase 3)."""

    summary_context: str
    overdue_banner: str | None = None
    business_problems: list[BusinessProblem] = Field(default_factory=list)
    action_points: list[ActionPoint] = Field(default_factory=list)
    deadlines: list[DeadlineItem] = Field(default_factory=list)
    keywords: list[KeywordItem] = Field(default_factory=list)
    parties: PartyMetadata = Field(default_factory=PartyMetadata)
    ocr_corrections: list[OcrCorrection] = Field(default_factory=list)
    german_numbered_appendix: str | None = None
    validation_warnings: list[str] = Field(default_factory=list)
    low_confidence_summary: str | None = None
    low_confidence_line_ids: list[str] = Field(default_factory=list)
    translation_pending: bool = False


class ExtractionResponse(BaseModel):
    """Serialized extraction attached to a document."""

    raw_german_text: str
    simple_english_text: str
    intelligence: LetterIntelligence
    ocr_engine_used: str
    ocr_confidence: float
    model_used: str
    updated_at: datetime


class DocumentResponse(BaseModel):
    """Document metadata and optional extraction payload."""

    id: str
    original_filename: str
    mime_type: str
    sha256_hash: str
    file_size_bytes: int
    status: DocumentStatus
    error_code: str | None = None
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime
    extraction: ExtractionResponse | None = None


class DocumentListResponse(BaseModel):
    """Cursor-paginated document listing (O(log N + k), no OFFSET)."""

    items: list[DocumentResponse]
    next_cursor: str | None = None
    total_count: int


class ProcessDocumentRequest(BaseModel):
    """Optional override parameters when triggering OCR + translation + extraction."""

    llm_mode: (
        Literal[
            "local_only",
            "hybrid",
            "cloud_preferred",
            "auto",
            "ollama",
            "api",
            "openai",
            "anthropic",
            "gemini",
        ]
        | None
    ) = None
    ocr_engine: (
        Literal["auto", "paddleocr", "rapidocr", "tesseract", "german_ocr_vlm", "mock"] | None
    ) = None
    fast_mode: bool | None = None
    cloud_vision_confirmed: bool = False
    cloud_full_page_confirmed: bool = False


class FieldFeedbackRequest(BaseModel):
    """User correction record for continuous review dataset building (never auto-trained)."""

    field_name: str = Field(min_length=1, max_length=80)
    wrong_value: str | None = Field(default=None, max_length=500)
    right_value: str = Field(min_length=1, max_length=500)


class FieldFeedbackResponse(BaseModel):
    """Confirmation returned after saving a field correction feedback record."""

    recorded: bool
    document_id: str
    field_name: str


class PurgeExpiredResponse(BaseModel):
    """Summary of expired documents purged by retention policy."""

    deleted_count: int
    retention_days: int
