"""Stage 5 aggregate deterministic field extraction runner."""

from __future__ import annotations

import logging
from datetime import date

from pydantic import BaseModel, Field

from app.services.extractors.citations import (
    TrafficAndCitationsBundle,
    extract_traffic_and_citations,
)
from app.services.extractors.common import FieldValue
from app.services.extractors.dates import extract_dates_and_deadlines
from app.services.extractors.directives import DirectiveBundle, extract_directives_and_risks
from app.services.extractors.iban_bank import extract_ibans_and_banks
from app.services.extractors.identifiers import IdentifiersBundle, extract_identifiers
from app.services.extractors.money import MoneyAuditResult, extract_money_and_audit
from app.services.extractors.parties import PartiesBundle, extract_parties_and_contacts
from app.services.extractors.vehicle import VehicleBundle, extract_vehicle_details
from app.services.ocr.base import OcrLine

logger = logging.getLogger(__name__)


class DeterministicExtractionResult(BaseModel):
    """Source-of-truth Stage 5 extraction output across all German official fields."""

    parties: PartiesBundle
    identifiers: IdentifiersBundle
    vehicle: VehicleBundle
    dates: list[FieldValue] = Field(default_factory=list)
    money: MoneyAuditResult
    ibans: list[FieldValue] = Field(default_factory=list)
    traffic_and_citations: TrafficAndCitationsBundle
    directives: DirectiveBundle = Field(default_factory=DirectiveBundle)
    notices: list[str] = Field(default_factory=list)


def run_deterministic_extractors(
    lines: list[OcrLine],
    *,
    margin_metadata: list[str] | None = None,
    key_values: dict[str, str] | None = None,
    reference_today: date | None = None,
    postal_days: int = 3,
    holiday_region: str = "BW",
) -> DeterministicExtractionResult:
    """Execute every pure Stage 5 extractor cleanly and aggregate validation notices."""
    parties = extract_parties_and_contacts(lines, key_values=key_values)
    identifiers = extract_identifiers(lines, margin_metadata=margin_metadata)
    vehicle = extract_vehicle_details(lines, key_values=key_values)
    dates, date_notices = extract_dates_and_deadlines(
        lines,
        reference_today=reference_today,
        postal_days=postal_days,
        holiday_region=holiday_region,
    )
    money = extract_money_and_audit(lines)
    ibans = extract_ibans_and_banks(lines)
    traffic = extract_traffic_and_citations(lines)

    # Unify plate if found by vehicle extractor
    if vehicle.plate and not any(
        str(vp.value) == str(vehicle.plate.value) for vp in traffic.vehicle_plates
    ):
        traffic.vehicle_plates.insert(0, vehicle.plate)
    # Also ensure reference tokens matching `Aktenzeichen` + vehicle plate are preserved
    if not identifiers.aktenzeichen and vehicle.plate:
        for ln in lines:
            if "aktenzeichen" in ln.text.lower() and str(vehicle.plate.value) in ln.text:
                identifiers.aktenzeichen.append(vehicle.plate)
                break

    first_deadline_iso: str | None = None
    has_overdue = False
    for dfv in dates:
        if isinstance(dfv.value, dict) and dfv.value.get("is_deadline"):
            if first_deadline_iso is None and dfv.value.get("iso_date"):
                first_deadline_iso = str(dfv.value["iso_date"])
            if dfv.value.get("is_overdue"):
                has_overdue = True

    # Only use verified contact_phone / direct_line / case_officer for action officer phone
    co_phone = next(
        (
            lp.normalized
            for lp in traffic.labeled_phones
            if lp.role in ("contact_phone", "direct_line", "case_officer")
        ),
        None,
    )
    directives = extract_directives_and_risks(
        lines,
        deadline_ref=first_deadline_iso,
        has_overdue_deadline=has_overdue,
        contact_officer=str(parties.contact_person.value) if parties.contact_person else None,
        contact_phone=co_phone,
    )

    if parties.sender is None:
        logger.debug("extractor parties.sender returned nothing")
    if parties.contact_person is None:
        logger.debug("extractor parties.contact_person returned nothing")
    if not identifiers.aktenzeichen and identifiers.steuernummer is None:
        logger.debug("extractor identifiers returned nothing")
    if not dates:
        logger.debug("extractor dates returned nothing")
    if not traffic.phones:
        logger.debug("extractor phones returned nothing")

    notices = list(dict.fromkeys([*date_notices, *money.notices]))
    if parties.opening_hours_notice:
        notices.append(parties.opening_hours_notice)
    for orig_em, fixed_em, reason in traffic.email_repairs:
        notices.append(f"{reason}: '{orig_em}' -> '{fixed_em}'.")
    for iban_fv in ibans:
        if iban_fv.notes:
            notices.append(iban_fv.notes)

    return DeterministicExtractionResult(
        parties=parties,
        identifiers=identifiers,
        vehicle=vehicle,
        dates=dates,
        money=money,
        ibans=ibans,
        traffic_and_citations=traffic,
        directives=directives,
        notices=notices,
    )
