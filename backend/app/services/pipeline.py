"""End-to-end 11-stage document processing pipeline with deterministic source-of-truth facts."""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuditLog, Document, Extraction
from app.schemas.document import (
    ActionPoint,
    BusinessProblem,
    ConditionItem,
    DeadlineItem,
    FormFieldItem,
    KeywordItem,
    LetterIntelligence,
    LineBBox,
    OcrCorrection,
    PartyMetadata,
    PortalCredential,
    ProcessingDetails,
    QRPaymentItem,
    StageExecutionItem,
    VehicleDetails,
)
from app.services.analyzer import (
    analyze_translated_letter,
    build_deterministic_fallback_summary,
)
from app.services.classifier import DocumentClassification, classify_document
from app.services.escalation import (
    evaluate_analysis_escalation_gates,
    evaluate_ocr_escalation_gates,
    evaluate_translation_escalation_gates,
    should_allow_hybrid_escalation,
    should_use_cloud_first,
)
from app.services.extractors import (
    DeterministicExtractionResult,
    run_deterministic_extractors,
)
from app.services.extractors.directives import contiguous_line_quote
from app.services.glossary import filter_and_dedupe_keywords, match_glossary_terms
from app.services.ingest import DebugArtifactWriter
from app.services.llm.base import LLMProvider
from app.services.llm.factory import (
    LLMUnavailableError,
    SafeCloudWithFallbackProvider,
    resolve_llm_provider,
)
from app.services.llm.runtime import DocBudgetTracker, StageExecutionRecord
from app.services.ocr.base import OcrLine
from app.services.ocr.factory import run_ocr
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.overlay_filter import (
    compute_dhash_hex,
    detect_form_fields,
    dhash_hamming_distance,
)
from app.services.ocr.text_cleaner import repair_german_ocr_lines_with_log
from app.services.qr_epc import parse_and_cross_validate_qrs
from app.services.storage import StorageBackend
from app.services.translator import (
    TranslationResult,
    sweep_leaked_placeholders,
    translate_german_to_simple_english,
)
from app.services.urgency import UrgencyResult, compute_urgency
from app.services.validator import run_stage10_validation
from app.services.vision import run_masked_crop_vision_escalation

logger = logging.getLogger(__name__)


def _assemble_letter_intelligence(
    *,
    clean_german: str,
    numbered_german: str,
    extracted: DeterministicExtractionResult,
    lines: list[OcrLine],
    doc_type: str,
    summary_text: str,
    action_points: list[ActionPoint],
    risks: list[BusinessProblem],
    questions_to_ask: list[str],
    next_steps: list[str],
    prompt_versions: dict[str, str],
    notices: list[str],
    ocr_corrections: list[OcrCorrection],
    mask_sensitive: bool,
    glossary_path_opt: object = None,
    classification_opt: DocumentClassification | None = None,
    urgency_opt: UrgencyResult | None = None,
    pipeline_level: str = "L1_DETERMINISTIC",
    your_options: list[str] | None = None,
    constraints: list[str] | None = None,
    enclosures_mentioned: list[str] | None = None,
    rights_and_appeal: str | None = None,
    things_not_in_scan: list[str] | None = None,
    other_references: list[dict[str, str]] | None = None,
    low_confidence_summary: str | None = None,
    low_confidence_line_ids: list[str] | None = None,
    translation_pending: bool = False,
    source_language: str = "de",
    machine_translated_source: bool = False,
    no_action_required: bool = False,
    no_action_reason: str | None = None,
    conditions: list[ConditionItem] | None = None,
    duplicate_of_doc_id: str | None = None,
    model_read_fields: list[str] | None = None,
    vision_requires_confirmation: bool = False,
    vision_preview_b64: str | None = None,
    processing_details: ProcessingDetails | None = None,
    detected_languages_per_page: dict[int, str] | None = None,
    orientation_angle: int = 0,
    cutoff_edges: list[str] | None = None,
    handwriting_detected: bool = False,
    evidence_photo_present: bool = False,
    form_fields: list[FormFieldItem] | None = None,
    qr_payments: list[QRPaymentItem] | None = None,
) -> LetterIntelligence:
    """Assemble final LetterIntelligence mapping Stage 5 facts, Stage 8/9 & glossary."""
    from pathlib import Path

    gpath = glossary_path_opt if isinstance(glossary_path_opt, Path) else None
    glossary_hits = match_glossary_terms(clean_german, glossary_path=gpath)
    dedup_kw = filter_and_dedupe_keywords(glossary_hits, max_items=12)
    keywords = [
        KeywordItem(term_de=g.term_de, term_en=g.term_en, category=g.category) for g in dedup_kw
    ]

    # Build Deadlines list strictly from deterministic date facts (only deadline roles!)
    deadlines: list[DeadlineItem] = []
    letter_date_iso: str | None = None
    overdue_banner: str | None = None
    for d_fv in extracted.dates:
        val = d_fv.value
        if not isinstance(val, dict):
            continue
        role = str(val.get("role", "event_date"))
        if role == "letter_date" and val.get("iso_date") and letter_date_iso is None:
            letter_date_iso = str(val["iso_date"])
        if val.get("is_deadline") or role in (
            "payment_due",
            "compliance_deadline",
            "response_deadline",
        ):
            if val.get("is_estimated"):
                desc = f"Estimated {val.get('raw_text')} deadline"
            elif role == "payment_due":
                desc = "Due date (Fälligkeitstag)"
            elif role == "compliance_deadline":
                incl_note = "inclusive" if val.get("inclusive") else "before"
                desc = f"Compliance deadline ({incl_note})"
            elif role == "response_deadline":
                desc = "Response deadline"
            else:
                desc = "Appointment / Deadline"

            d_over = val.get("days_overdue")
            is_ovd = bool(val.get("is_overdue", False))
            if is_ovd and isinstance(d_over, int) and overdue_banner is None:
                raw_d = val.get("raw_text") or val.get("iso_date") or ""
                overdue_banner = (
                    f"Deadline passed {d_over} days ago ({raw_d}). "
                    "Contact the office now; the situation may have changed."
                )

            deadlines.append(
                DeadlineItem(
                    description=desc,
                    iso_date=val.get("iso_date"),
                    raw_german_date=val.get("raw_text"),
                    is_urgent=bool(
                        val.get("is_relative")
                        or is_ovd
                        or role in ("payment_due", "compliance_deadline")
                    ),
                    is_relative=bool(val.get("is_relative", False)),
                    is_estimated=bool(val.get("is_estimated", False)),
                    is_overdue=is_ovd,
                    days_overdue=d_over if isinstance(d_over, int) else None,
                    inclusive=val.get("inclusive")
                    if isinstance(val.get("inclusive"), bool)
                    else None,
                    role=role,
                    line_id=val.get("line_id"),
                )
            )

    refs: list[str] = []
    if extracted.identifiers.steuernummer:
        refs.append(str(extracted.identifiers.steuernummer.value))
    for az in extracted.identifiers.aktenzeichen:
        refs.append(str(az.value))
    for cust in extracted.identifiers.customer_numbers:
        refs.append(str(cust.value))
    refs = list(dict.fromkeys(refs))

    amounts = [
        str(mf.value["formatted_eur"])
        for mf in extracted.money.items
        if isinstance(mf.value, dict) and "formatted_eur" in mf.value
    ]
    breakdown: dict[str, str] = {}
    if extracted.money.tax_amount is not None:
        breakdown["principal_tax"] = f"{extracted.money.tax_amount:.2f} EUR"
    if extracted.money.late_fee is not None:
        breakdown["late_fee"] = f"{extracted.money.late_fee:.2f} EUR"
    if extracted.money.total_amount is not None:
        breakdown["total_amount"] = f"{extracted.money.total_amount:.2f} EUR"
    if extracted.money.late_fee_check_passed is not None:
        breakdown["ao_240_check"] = (
            "passed" if extracted.money.late_fee_check_passed else "review_needed"
        )

    ibans_display: list[str] = []
    bics: list[str] = []
    banks: list[str] = []
    for iban_fv in extracted.ibans:
        if isinstance(iban_fv.value, dict):
            key_field = "iban_masked" if mask_sensitive else "iban"
            ibans_display.append(
                str(iban_fv.value.get(key_field, iban_fv.value.get("iban_masked", "")))
            )
            if iban_fv.value.get("bic"):
                bics.append(str(iban_fv.value["bic"]))
            if iban_fv.value.get("bank_name"):
                banks.append(str(iban_fv.value["bank_name"]))

    portals = [
        PortalCredential(
            url=p.url,
            login=p.login,
            pin_masked=(p.pin_masked if mask_sensitive else p.pin_raw),
        )
        for p in extracted.traffic_and_citations.portals
    ]

    veh_details: VehicleDetails | None = None
    if any(
        (
            extracted.vehicle.make,
            extracted.vehicle.vehicle_type,
            extracted.vehicle.vehicle_class,
            extracted.vehicle.plate,
        )
    ):
        veh_details = VehicleDetails(
            make=str(extracted.vehicle.make.value) if extracted.vehicle.make else None,
            vehicle_type=(
                str(extracted.vehicle.vehicle_type.value)
                if extracted.vehicle.vehicle_type
                else None
            ),
            vehicle_class=(
                str(extracted.vehicle.vehicle_class.value)
                if extracted.vehicle.vehicle_class
                else None
            ),
            plate=str(extracted.vehicle.plate.value) if extracted.vehicle.plate else None,
        )

    corrected_fields: list[str] = []
    if extracted.traffic_and_citations.email_repairs:
        corrected_fields.append("emails")
    if any(c.reason for c in ocr_corrections):
        corrected_fields.append("ocr_text")

    line_bboxes = [
        LineBBox(
            line_id=ln.line_id,
            page=ln.page,
            polygon=ln.polygon,
            text=ln.text,
        )
        for ln in lines
        if ln.polygon
    ]
    lvl = (
        "L2_LLM"
        if pipeline_level == "L2_LLM"
        else ("L0_OCR" if pipeline_level == "L0_OCR" else "L1_DETERMINISTIC")
    )
    urg_lvl = urgency_opt.level if urgency_opt else "normal"
    urg_reasons = urgency_opt.reasons if urgency_opt else []
    final_banner = (
        urgency_opt.overdue_banner
        if (urgency_opt and urgency_opt.overdue_banner)
        else overdue_banner
    )

    return LetterIntelligence(
        summary_context=summary_text,
        overdue_banner=final_banner,
        business_problems=risks,
        action_points=action_points,
        deadlines=deadlines,
        keywords=keywords,
        parties=PartyMetadata(
            sender=str(extracted.parties.sender.value) if extracted.parties.sender else None,
            office=str(extracted.parties.office.value) if extracted.parties.office else None,
            office_address=(
                str(extracted.parties.office_address.value)
                if extracted.parties.office_address
                else None
            ),
            recipient=str(extracted.parties.recipient.value)
            if extracted.parties.recipient
            else None,
            recipient_address=(
                str(extracted.parties.recipient_address.value)
                if extracted.parties.recipient_address
                else None
            ),
            contact_person=(
                str(extracted.parties.contact_person.value)
                if extracted.parties.contact_person
                else None
            ),
            opening_hours=(
                str(extracted.parties.opening_hours.value)
                if extracted.parties.opening_hours
                else None
            ),
            letter_date_iso=letter_date_iso,
            doc_type=doc_type,
            doc_label=classification_opt.doc_label if classification_opt else "",
            secondary_types=classification_opt.secondary_types if classification_opt else [],
            urgency_level=urg_lvl,
            urgency_reasons=urg_reasons,
            pipeline_level=lvl,
            consult_hint=classification_opt.consult_hint if classification_opt else "",
            reference_numbers=refs,
            payment_reference=(
                str(extracted.identifiers.payment_reference.value)
                if extracted.identifiers.payment_reference
                else None
            ),
            creditor_id=(
                str(extracted.identifiers.creditor_id.value)
                if extracted.identifiers.creditor_id
                else None
            ),
            vehicle_plates=[str(vp.value) for vp in extracted.traffic_and_citations.vehicle_plates],
            vehicle_details=veh_details,
            monetary_amounts=list(dict.fromkeys(amounts)),
            amount_due_eur=extracted.money.total_amount,
            refund_amount_eur=extracted.money.refund_amount,
            money_direction=extracted.money.net_direction,
            payment_breakdown=breakdown,
            bank_account_holder=(
                str(extracted.parties.bank_account_holder.value)
                if extracted.parties.bank_account_holder
                else None
            ),
            iban_masked=ibans_display,
            bic_codes=list(dict.fromkeys(bics)),
            bank_names=list(dict.fromkeys(banks)),
            portals=portals,
            citations=[str(c.value) for c in extracted.traffic_and_citations.citations],
            phones=extracted.traffic_and_citations.phones,
            labeled_phones=extracted.traffic_and_citations.labeled_phones,
            emails=extracted.traffic_and_citations.emails,
            urls=extracted.traffic_and_citations.urls,
            requested_documents=extracted.parties.requested_documents,
            requested_documents_by_option=extracted.parties.requested_documents_by_option,
            other_references=other_references or [],
            opening_hours_incomplete=extracted.parties.opening_hours_incomplete,
            opening_hours_notice=extracted.parties.opening_hours_notice,
            low_confidence_summary=low_confidence_summary,
            low_confidence_line_ids=low_confidence_line_ids or [],
            enclosures_mentioned=enclosures_mentioned or [],
            your_options=your_options or [],
            constraints=constraints or [],
            rights_and_appeal=rights_and_appeal,
            things_not_in_scan=things_not_in_scan or [],
            overdue_banner=final_banner,
            ocr_corrected_fields=corrected_fields,
            questions_to_ask=questions_to_ask,
            next_steps=next_steps,
            prompt_versions=prompt_versions,
            line_bboxes=line_bboxes,
            source_language=source_language,
            machine_translated_source=machine_translated_source,
            no_action_required=no_action_required,
            no_action_reason=no_action_reason,
            conditions=conditions or [],
            duplicate_of_doc_id=duplicate_of_doc_id,
            model_read_fields=model_read_fields or [],
            vision_requires_confirmation=vision_requires_confirmation,
            vision_preview_b64=vision_preview_b64,
            processing_details=processing_details,
            detected_languages_per_page=detected_languages_per_page or {},
            orientation_angle=orientation_angle,
            cutoff_edges=cutoff_edges or [],
            handwriting_detected=handwriting_detected,
            evidence_photo_present=evidence_photo_present,
            form_fields=form_fields or [],
            qr_payments=qr_payments or [],
        ),
        ocr_corrections=ocr_corrections,
        german_numbered_appendix=numbered_german,
        validation_warnings=notices,
        low_confidence_summary=low_confidence_summary,
        low_confidence_line_ids=low_confidence_line_ids or [],
        translation_pending=translation_pending,
    )


async def process_document_pipeline(
    *,
    doc: Document,
    db: Session,
    storage: StorageBackend,
    settings: Settings,
    llm_mode_override: str | None = None,
    ocr_engine_override: str | None = None,
    fast_mode_override: bool | None = None,
    reference_today: date | None = None,
    cloud_vision_confirmed: bool = False,
    cloud_full_page_confirmed: bool = False,
) -> Document:
    """Execute Stages 0–10 safely with deterministic facts and non-fatal LLM/cloud escalation."""
    debug = DebugArtifactWriter(
        enabled=settings.debug_artifacts,
        root_dir=settings.debug_dir,
        doc_id=doc.id,
    )
    budget_tracker = DocBudgetTracker(
        max_usd=settings.cloud_max_usd_per_doc,
        max_tokens=settings.cloud_max_tokens_per_doc,
    )
    sent_audit_log: list[dict[str, Any]] = []
    effective_mode = llm_mode_override or settings.llm_mode
    try:
        doc.status = "PREPROCESSING"
        doc.error_code = None
        doc.error_detail = None
        db.commit()

        # Check exact duplicate via SHA-256 against prior owner uploads
        dup_doc = db.scalar(
            select(Document)
            .where(
                Document.owner_id == doc.owner_id,
                Document.sha256_hash == doc.sha256_hash,
                Document.id != doc.id,
            )
            .order_by(Document.created_at.desc())
        )
        duplicate_of_id = dup_doc.id if dup_doc is not None else None

        raw_bytes = storage.get_bytes(doc.storage_key)

        # Stage 0 -> Stage 2: Ingest, OpenCV Preprocessing, OCR (process-isolated when PaddleOCR)
        ocr_result = await run_ocr(
            file_bytes=raw_bytes,
            mime_type=doc.mime_type,
            settings=settings,
            engine_override=ocr_engine_override,
            debug=debug,
        )

        # Stage 3: Layout reconstruction (blocks, 2-col header, KV pairing, hours re-OCR)
        layout = reconstruct_layout(
            raw_lines=ocr_result.lines or None,
            raw_text=None if ocr_result.lines else ocr_result.text,
            image_bytes=raw_bytes,
        )
        debug.save_json(
            "dropped_lines.json",
            [rec.model_dump() for rec in layout.dropped_line_records],
        )

        # Stage 4: Dictionary + rule German OCR repair (no LLM, records transparent corrections)
        repaired_lines, cleaner_warnings, ocr_corrections = repair_german_ocr_lines_with_log(
            layout.lines, glossary_path=settings.glossary_path
        )
        numbered_german = "\n".join(f"[{ln.line_id}] {ln.text}" for ln in repaired_lines)
        clean_german = "\n".join(ln.text for ln in repaired_lines)
        debug.save_text("stage3_4_clean_german_numbered.txt", numbered_german)

        doc.status = "OCR_DONE"
        db.commit()

        # Stage 5: Deterministic source-of-truth extraction
        extracted = run_deterministic_extractors(
            repaired_lines,
            margin_metadata=layout.margin_metadata,
            key_values=layout.key_values,
            reference_today=reference_today,
            postal_days=settings.postal_days,
            holiday_region=settings.holiday_region,
        )
        for orig_em, fixed_em, reason in extracted.traffic_and_citations.email_repairs:
            ocr_corrections.append(
                OcrCorrection(original=orig_em, corrected=fixed_em, reason=reason, confidence=0.95)
            )
        debug.save_json("stage5_deterministic.json", extracted.model_dump())

        # Stage 6: Rule-first document classifier + QR/form/dHash cross-checks
        classification = classify_document(clean_german, extracted)
        debug.save_json("stage6_classification.json", classification.model_dump())

        ocr_valid_ibans = [
            str(fv.value.get("iban"))
            for fv in extracted.ibans
            if isinstance(fv.value, dict)
            and fv.value.get("checksum_valid")
            and fv.value.get("iban")
        ]
        qr_payments, qr_notices, qr_recovered_ibans = parse_and_cross_validate_qrs(
            ocr_result.qr_payloads,
            ocr_valid_ibans=ocr_valid_ibans,
            ocr_total_amount=extracted.money.total_amount,
        )
        # If QR holds a mod-97 validated IBAN missed by OCR, promote it cleanly into bank details
        existing_ibans_set = {
            str(fv.value.get("iban")) for fv in extracted.ibans if isinstance(fv.value, dict)
        }
        from app.services.extractors.common import FieldValue

        for qr_ib in qr_recovered_ibans:
            if qr_ib["iban"] not in existing_ibans_set:
                extracted.ibans.append(
                    FieldValue(
                        value={
                            "iban": qr_ib["iban"],
                            "iban_masked": qr_ib["iban"][:4] + " **** **** " + qr_ib["iban"][-4:],
                            "bic": qr_ib["bic"] or None,
                            "bank_name": qr_ib["bank_name"] or None,
                            "checksum_valid": True,
                        },
                        line_id="QR",
                        confidence=0.99,
                        status="verified",
                        validators_passed=["epc_qr_mod97"],
                    )
                )
        form_fields = detect_form_fields(repaired_lines)

        # Perceptual hash near-duplicate check for images (handles re-compressed duplicates)
        audit_dir_root = settings.storage_local_dir.parent / "audit"
        audit_dir_root.mkdir(parents=True, exist_ok=True)
        dhash_idx_file = audit_dir_root / "dhash_index.json"
        if duplicate_of_id is None and doc.mime_type.startswith("image/"):
            dhash_val = compute_dhash_hex(raw_bytes)
            if dhash_val:
                try:
                    dhash_map: dict[str, str] = (
                        json.loads(dhash_idx_file.read_text(encoding="utf-8"))
                        if dhash_idx_file.is_file()
                        else {}
                    )
                except Exception:
                    dhash_map = {}
                for prev_id, prev_hash in dhash_map.items():
                    if prev_id != doc.id and dhash_hamming_distance(dhash_val, prev_hash) <= 6:
                        duplicate_of_id = prev_id
                        break
                dhash_map[doc.id] = dhash_val
                dhash_idx_file.write_text(json.dumps(dhash_map), encoding="utf-8")

        # Collect PII secrets for reversible cloud masking if CLOUD_ENABLED=true
        extra_secrets = [
            s
            for s in (
                str(extracted.parties.recipient.value) if extracted.parties.recipient else "",
                str(extracted.parties.recipient_address.value)
                if extracted.parties.recipient_address
                else "",
            )
            if s
        ]

        # Resolve LLM provider (local_only / hybrid / cloud_preferred with fail-closed PII mask)
        provider: LLMProvider | None = None
        redact_pii = False
        stage_notices: list[str] = []
        if duplicate_of_id is not None:
            stage_notices.append(
                f"Duplicate warning: this letter was already processed ({duplicate_of_id})."
            )
        stage_notices.extend(qr_notices)
        use_fast = settings.fast_mode if fast_mode_override is None else fast_mode_override

        person_names = [
            s
            for s in (
                str(extracted.parties.recipient.value) if extracted.parties.recipient else "",
                str(extracted.parties.contact_person.value)
                if extracted.parties.contact_person
                else "",
            )
            if s
        ]
        addresses = [
            str(extracted.parties.recipient_address.value)
            for _ in (1,)
            if extracted.parties.recipient_address and extracted.parties.recipient_address.value
        ]
        references = [
            *[str(az.value) for az in extracted.identifiers.aktenzeichen if az.value],
            *(
                [str(extracted.identifiers.payment_reference.value)]
                if extracted.identifiers.payment_reference
                and extracted.identifiers.payment_reference.value
                else []
            ),
            *(
                [str(extracted.identifiers.steuernummer.value)]
                if extracted.identifiers.steuernummer and extracted.identifiers.steuernummer.value
                else []
            ),
        ]
        plates = [
            str(vp.value) for vp in extracted.traffic_and_citations.vehicle_plates if vp.value
        ]
        logins = [
            str(p.login.value) if hasattr(p.login, "value") else str(p.login)
            for p in getattr(extracted.identifiers, "portals", [])
            if getattr(p, "login", None)
        ]

        try:
            provider, redact_pii = await resolve_llm_provider(
                settings,
                mode_override=llm_mode_override,
                extra_pii_secrets=extra_secrets,
                person_names=person_names,
                addresses=addresses,
                references=references,
                plates=plates,
                phones=list(extracted.traffic_and_citations.phones),
                logins=logins,
                budget_tracker=budget_tracker,
                sent_audit_log=sent_audit_log,
            )
        except LLMUnavailableError as exc:
            if llm_mode_override in ("api", "openai", "anthropic", "gemini", "cloud_preferred"):
                raise
            stage_notices.append(
                f"LLM unavailable ({exc}); generated deterministic fallback summary."
            )

        cloud_allowed = settings.cloud_is_allowed(effective_mode)
        use_hybrid = should_allow_hybrid_escalation(effective_mode, cloud_allowed=cloud_allowed)
        cloud_first = should_use_cloud_first(effective_mode, cloud_allowed=cloud_allowed)
        is_safe_wrapper = isinstance(provider, SafeCloudWithFallbackProvider)
        local_primary: LLMProvider | None = (
            provider._local
            if (isinstance(provider, SafeCloudWithFallbackProvider) and use_hybrid)
            else provider
        )
        cloud_escalator: LLMProvider | None = (
            provider
            if (isinstance(provider, SafeCloudWithFallbackProvider) and (use_hybrid or cloud_first))
            else None
        )

        # P3 Vision Policy: masked crops only on failed local OCR gates when user confirmed
        model_read_fields: list[str] = []
        vision_requires_confirm = False
        vision_preview_b64: str | None = None
        ocr_reasons = evaluate_ocr_escalation_gates(
            ocr_result=ocr_result,
            extracted=extracted,
            classification=classification,
            conf_threshold=settings.escalation_ocr_conf_threshold,
        )
        if ocr_reasons and doc.mime_type.startswith("image/"):
            if (
                cloud_escalator is not None
                and settings.cloud_vision_enabled
                and cloud_vision_confirmed
            ):
                existing_ibans = {
                    str(fv.value.get("iban"))
                    for fv in extracted.ibans
                    if isinstance(fv.value, dict) and fv.value.get("checksum_valid")
                }
                v_out = await run_masked_crop_vision_escalation(
                    image_bytes=raw_bytes,
                    lines=repaired_lines,
                    provider=cloud_escalator,
                    sensitive_mask_boxes=ocr_result.photo_boxes,
                    handwriting_boxes=ocr_result.handwriting_boxes,
                    existing_valid_ibans=existing_ibans,
                    conf_threshold=settings.escalation_ocr_conf_threshold,
                    max_crops=settings.cloud_max_crops_per_doc,
                    allow_full_page=cloud_full_page_confirmed,
                    prompts_dir=settings.prompts_dir,
                )
                vision_requires_confirm = v_out.requires_full_page_confirmation
                vision_preview_b64 = v_out.full_page_preview_b64
                if v_out.validated_iban_repairs:
                    model_read_fields.append("iban_model_read")
                if v_out.validated_date_repairs:
                    model_read_fields.append("date_model_read")
                if v_out.validated_amount_repairs:
                    model_read_fields.append("amount_model_read")
                stage_notices.extend(v_out.notices)
            elif use_hybrid or cloud_first:
                vision_requires_confirm = bool(
                    any("handwriting" in r or "ocr_confidence" in r for r in ocr_reasons)
                )

        # Stage 7: Literal chunked translation (local first in hybrid; escalate ONLY if gate fails)
        extra_entities: list[str] = [
            *(
                [str(extracted.identifiers.payment_reference.value)]
                if extracted.identifiers.payment_reference
                else []
            ),
            *[str(az.value) for az in extracted.identifiers.aktenzeichen],
        ]
        trans_provider = provider if cloud_first else local_primary
        try:
            translation = await translate_german_to_simple_english(
                german_text=clean_german,
                provider=trans_provider,
                redact_pii=redact_pii,
                extra_entities=extra_entities,
                glossary_path=settings.glossary_path,
                prompts_dir=settings.prompts_dir,
                fast_mode=use_fast,
                opus_mt_model=settings.opus_mt_model,
                target_language=settings.target_language,
                source_language=ocr_result.detected_language,
            )
        except Exception as exc:
            logger.warning("Stage 7 translation fallback triggered: %s", exc)
            stage_notices.append(f"Translation fallback ({exc}).")
            translation = TranslationResult(
                simple_english_text=f"[translation unavailable]\n{clean_german}",
                model_used="unavailable",
                notices=[f"Translation stage failed: {exc}"],
            )

        trans_esc_reasons = evaluate_translation_escalation_gates(
            translation_available=translation.translation_available,
            translation_notices=translation.notices,
            ollama_offline=(local_primary is None),
            opus_unavailable=use_fast,
        )
        if (
            use_hybrid
            and not use_fast
            and trans_esc_reasons
            and cloud_escalator is not None
            and not budget_tracker.budget_exceeded
            and ocr_result.detected_language != settings.target_language
        ):
            try:
                translation = await translate_german_to_simple_english(
                    german_text=clean_german,
                    provider=cloud_escalator,
                    redact_pii=False,
                    extra_entities=extra_entities,
                    glossary_path=settings.glossary_path,
                    prompts_dir=settings.prompts_dir,
                    fast_mode=False,
                    use_cache=False,
                    target_language=settings.target_language,
                    source_language=ocr_result.detected_language,
                    stage_opts={
                        "escalated": True,
                        "escalation_reason": "; ".join(trans_esc_reasons),
                    },
                )
            except Exception as exc:
                stage_notices.append(f"Cloud translation escalation failed: {exc}")

        if trans_provider is not None and not is_safe_wrapper and not use_fast:
            budget_tracker.record(
                StageExecutionRecord(
                    stage="translate",
                    engine=f"local:{getattr(trans_provider, 'provider_name', 'ollama')}",
                    model=translation.model_used,
                )
            )
        doc.status = "TRANSLATED"
        db.commit()

        # Stage 8/9: Structured JSON analysis + deterministic template fallback + P4 escalation
        ana_provider = provider if cloud_first else local_primary
        if use_fast or ana_provider is None:
            analysis = build_deterministic_fallback_summary(
                extracted=extracted, classification=classification, lines=repaired_lines
            )
        else:
            try:
                analysis = await analyze_translated_letter(
                    english_text=translation.simple_english_text,
                    extracted=extracted,
                    classification=classification,
                    lines=repaired_lines,
                    provider=ana_provider,
                    redact_pii=redact_pii,
                    prompts_dir=settings.prompts_dir,
                )
            except Exception as exc:
                logger.warning("Stage 8 analysis fell back to Stage 9 template: %s", exc)
                analysis = build_deterministic_fallback_summary(
                    extracted=extracted, classification=classification, lines=repaired_lines
                )
                analysis.notices.append(f"Stage 8 analysis fallback: {exc}")

        has_deadlines = any(
            isinstance(d.value, dict) and d.value.get("is_deadline") for d in extracted.dates
        )
        ana_esc_reasons = evaluate_analysis_escalation_gates(
            used_fallback=analysis.used_fallback,
            verification_dropped_count=len(analysis.verification_dropped_claims),
            total_claims_count=max(
                1,
                len(analysis.action_points)
                + len(analysis.risks)
                + len(analysis.verification_dropped_claims),
            ),
            has_deadlines=has_deadlines,
            action_points_count=len(analysis.action_points),
            doc_type=classification.doc_type,
            drop_ratio_threshold=settings.escalation_claims_drop_ratio,
        )
        if (
            use_hybrid
            and not use_fast
            and ana_esc_reasons
            and cloud_escalator is not None
            and not budget_tracker.budget_exceeded
            and translation.translation_available
        ):
            try:
                analysis = await analyze_translated_letter(
                    english_text=translation.simple_english_text,
                    extracted=extracted,
                    classification=classification,
                    lines=repaired_lines,
                    provider=cloud_escalator,
                    redact_pii=False,
                    prompts_dir=settings.prompts_dir,
                    stage_opts={
                        "escalated": True,
                        "escalation_reason": "; ".join(ana_esc_reasons),
                    },
                )
            except Exception as exc:
                stage_notices.append(f"Cloud analysis escalation failed: {exc}")

        if ana_provider is not None and not is_safe_wrapper and not use_fast:
            budget_tracker.record(
                StageExecutionRecord(
                    stage="analyze",
                    engine=f"local:{getattr(ana_provider, 'provider_name', 'ollama')}",
                    model=analysis.model_used,
                )
            )
        elif analysis.used_fallback:
            budget_tracker.record(
                StageExecutionRecord(
                    stage="analyze",
                    engine="deterministic",
                    model="template_fallback",
                )
            )

        # Map analyzed actions & risks into persisted schemas (contiguous line quotes)
        action_points: list[ActionPoint] = []
        for act in analysis.action_points:
            q_txt, _rng = contiguous_line_quote(repaired_lines, act.line_ids)
            action_points.append(
                ActionPoint(
                    action=act.text,
                    title=act.title,
                    alternatives=act.alternatives,
                    constraints=act.constraints,
                    deadline_ref=act.deadline_ref,
                    owner_hint=act.owner,
                    priority=act.priority,
                    provenance=act.provenance,
                    source_quote_de=q_txt,
                    source_line_ids=act.line_ids,
                )
            )
        risks: list[BusinessProblem] = []
        for risk in analysis.risks:
            q_txt, q_rng = contiguous_line_quote(repaired_lines, risk.line_ids)
            risks.append(
                BusinessProblem(
                    issue=risk.text,
                    severity=risk.severity,
                    consequence=risk.consequence,
                    source_quote_de=q_txt,
                    line_range=q_rng or risk.line_range,
                )
            )

        # Final placeholder safety sweep across outputs before Stage 10 validation & persistence
        scrubbed_eng, gate_eng_notes = sweep_leaked_placeholders(
            translation.simple_english_text, fallback_german=clean_german
        )
        translation.simple_english_text = scrubbed_eng
        scrubbed_summary, gate_sum_notes = sweep_leaked_placeholders(analysis.plain_summary)
        analysis.plain_summary = scrubbed_summary
        stage_notices.extend([*gate_eng_notes, *gate_sum_notes])

        # Stage 10: Cross-validation, evidence invariant & grouped low-confidence notices
        val_report = run_stage10_validation(
            german_text=clean_german,
            extracted=extracted,
            classification=classification,
            translation=translation,
            analysis=analysis,
            layout_notices=layout.table_notices,
            cleaner_notices=cleaner_warnings,
            lines=repaired_lines,
        )
        all_notices = list(
            dict.fromkeys([*ocr_result.warnings, *stage_notices, *val_report.notices])
        )
        debug.save_json("stage10_validation.json", val_report.model_dump())

        other_refs: list[dict[str, str]] = []
        for oref in extracted.identifiers.other_references:
            if isinstance(oref.value, dict):
                other_refs.append(
                    {
                        "label": str(oref.value.get("label", "Reference")),
                        "value": str(oref.value.get("value", "")),
                        "line_id": oref.line_id or "",
                    }
                )
        for ukv in layout.unresolved_kv_values:
            other_refs.append(
                {
                    "label": str(ukv.get("label", "Info Block Value")),
                    "value": str(ukv.get("value", "")),
                    "line_id": str(ukv.get("line_id", "")),
                }
            )

        urgency = compute_urgency(
            clean_german=clean_german,
            extracted=extracted,
            classification=classification,
        )
        p_level = (
            "L2_LLM"
            if (provider is not None and not use_fast and not analysis.used_fallback)
            else "L1_DETERMINISTIC"
        )
        extra_missing_scan = list(analysis.things_not_in_scan)
        if layout.has_back_page_reference:
            bp_msg = "Letter references reverse/back page; ensure back page was scanned."
            if bp_msg not in extra_missing_scan:
                extra_missing_scan.append(bp_msg)

        # Persist strictly masked outbound payload audit log for "What was sent" viewer
        budget_summary = budget_tracker.summary_dict()
        audit_payload = {
            "document_id": doc.id,
            "calls": sent_audit_log,
            "total_tokens": budget_summary["total_tokens"],
            "total_cost_usd": budget_summary["total_cost_usd"],
        }
        debug.save_json("cloud_sent_payloads.json", audit_payload)
        audit_dir = settings.storage_local_dir.parent / "audit"
        audit_dir.mkdir(parents=True, exist_ok=True)
        (audit_dir / f"{doc.id}_sent_payload.json").write_text(
            json.dumps(audit_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        condition_items: list[ConditionItem] = []
        for cond in analysis.conditions:
            c_quote, _crng = contiguous_line_quote(repaired_lines, cond.line_ids)
            condition_items.append(
                ConditionItem(
                    if_condition=cond.if_condition,
                    then_outcome=cond.then_outcome,
                    source_line_ids=cond.line_ids,
                    source_quote_de=c_quote,
                )
            )
        proc_details = ProcessingDetails(
            mode=effective_mode,
            total_tokens=int(budget_summary["total_tokens"]),
            total_cost_usd=float(budget_summary["total_cost_usd"]),
            budget_exceeded=bool(budget_summary["budget_exceeded"]),
            stages=[StageExecutionItem.model_validate(s) for s in budget_summary["stages"]],
        )
        is_mt_english = ocr_result.detected_language.lower().startswith("en")

        display_german = layout.clean_german_reflowed or clean_german
        intelligence = _assemble_letter_intelligence(
            clean_german=clean_german,
            numbered_german=numbered_german,
            extracted=extracted,
            lines=repaired_lines,
            doc_type=classification.doc_type,
            summary_text=analysis.plain_summary,
            action_points=action_points,
            risks=risks,
            questions_to_ask=analysis.questions_to_ask,
            next_steps=analysis.next_steps,
            prompt_versions={
                "translation": translation.prompt_version,
                "analysis": analysis.prompt_version,
            },
            notices=all_notices,
            ocr_corrections=ocr_corrections,
            mask_sensitive=settings.mask_sensitive,
            glossary_path_opt=settings.glossary_path,
            classification_opt=classification,
            urgency_opt=urgency,
            pipeline_level=p_level,
            your_options=analysis.your_options,
            constraints=analysis.constraints,
            enclosures_mentioned=analysis.enclosures_mentioned,
            rights_and_appeal=analysis.rights_and_appeal,
            things_not_in_scan=extra_missing_scan,
            other_references=other_refs,
            low_confidence_summary=val_report.low_confidence_summary,
            low_confidence_line_ids=val_report.low_confidence_line_ids,
            translation_pending=(not translation.translation_available),
            source_language=ocr_result.detected_language,
            machine_translated_source=is_mt_english,
            no_action_required=analysis.no_action_required,
            no_action_reason=analysis.no_action_reason,
            conditions=condition_items,
            duplicate_of_doc_id=duplicate_of_id,
            model_read_fields=model_read_fields,
            vision_requires_confirmation=vision_requires_confirm,
            vision_preview_b64=vision_preview_b64,
            processing_details=proc_details,
            detected_languages_per_page=ocr_result.detected_languages_per_page,
            orientation_angle=ocr_result.orientation_angle,
            cutoff_edges=ocr_result.cutoff_edges,
            handwriting_detected=ocr_result.handwriting_detected,
            evidence_photo_present=ocr_result.evidence_photo_present,
            form_fields=form_fields,
            qr_payments=qr_payments,
        )

        extraction = doc.extraction or Extraction(document_id=doc.id)
        # Default clean German reflowed without [Lxxx] prefixes; [Lxxx] stored in appendix
        extraction.raw_german_text = display_german or clean_german or numbered_german
        extraction.simple_english_text = translation.simple_english_text
        extraction.summary_context = intelligence.summary_context
        extraction.business_problems_json = json.dumps(
            [p.model_dump() for p in intelligence.business_problems], ensure_ascii=False
        )
        extraction.action_points_json = json.dumps(
            [a.model_dump() for a in intelligence.action_points], ensure_ascii=False
        )
        extraction.keywords_json = json.dumps(
            [k.model_dump() for k in intelligence.keywords], ensure_ascii=False
        )
        extraction.deadlines_json = json.dumps(
            [d.model_dump() for d in intelligence.deadlines], ensure_ascii=False
        )
        extraction.parties_json = json.dumps(intelligence.parties.model_dump(), ensure_ascii=False)
        extraction.validation_warnings_json = json.dumps(all_notices, ensure_ascii=False)
        extraction.ocr_engine_used = ocr_result.engine_used
        extraction.ocr_confidence = ocr_result.confidence
        extraction.model_used = analysis.model_used or translation.model_used

        if doc.extraction is None:
            db.add(extraction)
        doc.status = "READY"
        db.add(
            AuditLog(
                actor_id=doc.owner_id,
                document_id=doc.id,
                action="PROCESS_COMPLETE",
                detail=f"doc_type={classification.doc_type}, ocr={ocr_result.engine_used}",
            )
        )
        db.commit()
        db.refresh(doc)
        return doc
    except Exception as exc:
        db.rollback()
        try:
            doc.status = "FAILED"
            doc.error_code = type(exc).__name__
            doc.error_detail = str(exc)[:500]
            db.add(
                AuditLog(
                    actor_id=doc.owner_id,
                    document_id=doc.id,
                    action="PROCESS_FAILED",
                    detail=doc.error_code,
                )
            )
            db.commit()
            db.refresh(doc)
        except Exception:
            db.rollback()
        raise


async def retry_translation_from_cache(
    *,
    doc: Document,
    db: Session,
    settings: Settings,
    llm_mode_override: str | None = None,
    fast_mode_override: bool | None = None,
) -> Document:
    """Re-run translation (Stage 7) and refresh Stage 8 summary reusing cached OCR/extraction."""
    if doc.extraction is None or not doc.extraction.raw_german_text.strip():
        raise RuntimeError("No cached OCR extraction found; run full analysis first.")

    ext = doc.extraction
    parties = PartyMetadata.model_validate(json.loads(ext.parties_json))
    provider: LLMProvider | None = None
    redact_pii = False
    use_fast = settings.fast_mode if fast_mode_override is None else fast_mode_override
    extra_secrets = [s for s in (parties.recipient, parties.recipient_address) if s]

    try:
        provider, redact_pii = await resolve_llm_provider(
            settings,
            mode_override=llm_mode_override,
            extra_pii_secrets=extra_secrets,
        )
    except LLMUnavailableError as exc:
        if llm_mode_override in ("api", "openai", "anthropic", "gemini"):
            raise
        logger.info("Retry translation running offline fallback (%s)", exc)

    extra_entities = [
        *([parties.payment_reference] if parties.payment_reference else []),
        *parties.reference_numbers,
    ]
    translation = await translate_german_to_simple_english(
        german_text=ext.raw_german_text,
        provider=provider,
        redact_pii=redact_pii,
        extra_entities=extra_entities,
        glossary_path=settings.glossary_path,
        prompts_dir=settings.prompts_dir,
        fast_mode=use_fast,
        opus_mt_model=settings.opus_mt_model,
        use_cache=True,
        target_language=settings.target_language,
    )
    scrubbed_eng, gate_notes = sweep_leaked_placeholders(
        translation.simple_english_text, fallback_german=ext.raw_german_text
    )
    ext.simple_english_text = scrubbed_eng
    ext.model_used = translation.model_used

    warnings = [str(w) for w in json.loads(ext.validation_warnings_json)]
    if translation.translation_available:
        stale_prefixes = (
            "translation pending",
            "llm unavailable",
            "translation check failed",
            "translation stage failed",
        )
        warnings = [w for w in warnings if not any(sp in w.lower() for sp in stale_prefixes)]
    else:
        warnings = [w for w in warnings if "translation pending" not in w.lower()]
    warnings.extend(gate_notes)
    warnings.extend(translation.notices)

    if provider is not None and not use_fast and translation.translation_available:
        cached_lines = [
            OcrLine(
                line_id=bb.line_id,
                page=bb.page,
                polygon=bb.polygon,
                text=bb.text,
            )
            for bb in parties.line_bboxes
            if bb.text.strip()
        ] or [
            OcrLine(line_id=f"L{idx:03d}", text=ln.strip())
            for idx, ln in enumerate(ext.raw_german_text.splitlines(), 1)
            if ln.strip()
        ]
        extracted = run_deterministic_extractors(
            cached_lines,
            postal_days=settings.postal_days,
            holiday_region=settings.holiday_region,
        )
        classification = classify_document(ext.raw_german_text, extracted)
        try:
            analysis = await analyze_translated_letter(
                english_text=scrubbed_eng,
                extracted=extracted,
                classification=classification,
                lines=cached_lines,
                provider=provider,
                redact_pii=redact_pii,
                prompts_dir=settings.prompts_dir,
            )
            ext.summary_context = analysis.plain_summary
            if analysis.model_used:
                ext.model_used = analysis.model_used
            if not analysis.used_fallback:
                parties.pipeline_level = "L2_LLM"
            parties.prompt_versions = {
                "translation": translation.prompt_version,
                "analysis": analysis.prompt_version,
            }
            if analysis.action_points:
                new_actions = [
                    ActionPoint(
                        action=act.text,
                        title=act.title,
                        alternatives=act.alternatives,
                        constraints=act.constraints,
                        deadline_ref=act.deadline_ref,
                        owner_hint=act.owner,
                        priority=act.priority,
                        provenance=act.provenance,
                        source_quote_de=contiguous_line_quote(cached_lines, act.line_ids)[0],
                        source_line_ids=act.line_ids,
                    )
                    for act in analysis.action_points
                ]
                ext.action_points_json = json.dumps(
                    [a.model_dump() for a in new_actions], ensure_ascii=False
                )
            if analysis.risks:
                new_risks = [
                    BusinessProblem(
                        issue=risk.text,
                        severity=risk.severity,
                        consequence=risk.consequence,
                        source_quote_de=contiguous_line_quote(cached_lines, risk.line_ids)[0],
                        line_range=(
                            contiguous_line_quote(cached_lines, risk.line_ids)[1] or risk.line_range
                        ),
                    )
                    for risk in analysis.risks
                ]
                ext.business_problems_json = json.dumps(
                    [r.model_dump() for r in new_risks], ensure_ascii=False
                )
            ext.parties_json = json.dumps(parties.model_dump(), ensure_ascii=False)
            warnings.extend(analysis.notices)
        except Exception as exc:
            logger.warning("Retry Stage 8 analysis failed non-fatally (%s)", exc)
            warnings.append(f"Stage 8 analysis fallback after retry: {exc}")

    ext.validation_warnings_json = json.dumps(list(dict.fromkeys(warnings)), ensure_ascii=False)
    db.add(
        AuditLog(
            actor_id=doc.owner_id,
            document_id=doc.id,
            action="TRANSLATION_RETRIED",
            detail=f"model={translation.model_used}, available={translation.translation_available}",
        )
    )
    db.commit()
    db.refresh(doc)
    return doc
