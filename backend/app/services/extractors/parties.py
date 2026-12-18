"""Deterministic extractor for German letter sender, recipient address window & contact person."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.services.config_registry import load_config_registry
from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine


def _authority_keywords_from_registry() -> tuple[str, ...]:
    reg = load_config_registry()
    kws = [p for pats in reg.authority_categories.values() for p in pats]
    if kws:
        return tuple(dict.fromkeys(kws))
    return (
        "Finanzamt",
        "Landratsamt",
        "Bußgeldstelle",
        "Straßenverkehrsamt",
        "Amtsgericht",
        "Stadtverwaltung",
        "Jobcenter",
        "Rentenversicherung",
        "Krankenkasse",
        "Inkasso",
    )


def _doc_request_cues_from_registry() -> list[tuple[str, str]]:
    reg = load_config_registry()
    if reg.requested_document_cues:
        return [(c.key.lower(), c.label_en) for c in reg.requested_document_cues]
    return []


_EMPFAENGER_RE = re.compile(r"\bEmpfänger\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]{3,80})", re.IGNORECASE)
_KONTOINHABER_RE = re.compile(
    r"\bKontoinhaber\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]{3,80})", re.IGNORECASE
)
_RECIPIENT_TITLE_RE = re.compile(r"^\s*(?:Herrn|Herr|Frau|Firma)\b(.*)$", re.IGNORECASE)
_AUSKUNFT_RE = re.compile(
    r"(?:Auskunft\s+erteilt|Bearbeiter(?:/in)?|Bearbeterin)\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]{3,80})",
    re.IGNORECASE,
)
_DIENSTGEBAEUDE_RE = re.compile(
    r"Dienstgebäude\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]{4,90})", re.IGNORECASE
)
_HOURS_LABEL_RE = re.compile(
    r"(?:Öffnungszeiten|Sprechzeiten)\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]+)", re.IGNORECASE
)
_SALUTATION_RE = re.compile(r"Sehr\s+geehrte[r]?\s+(?:Herr|Frau)\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+)")
_PLZ_CITY_RE = re.compile(r"\b\d{5}\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-\s]{2,40}\b")

_DOC_REQUEST_MAP: list[tuple[str, str]] = [
    ("versicherungsbestätigung", "New liability insurance confirmation (Versicherungsbestätigung)"),
    ("fahrzeugpapiere", "Vehicle registration documents (Fahrzeugpapiere)"),
    ("kennzeichenschilder", "Vehicle number plates (Kennzeichenschilder)"),
    ("anhörungsbogen", "Completed hearing form (Anhörungsbogen)"),
    ("belege", "Requested supporting receipts (Belege)"),
]


class PartiesBundle(BaseModel):
    """Structured deterministic sender, office, recipient, address, hours & contact officer."""

    sender: FieldValue | None = None
    office: FieldValue | None = None
    office_address: FieldValue | None = None
    recipient: FieldValue | None = None
    recipient_address: FieldValue | None = None
    contact_person: FieldValue | None = None
    opening_hours: FieldValue | None = None
    opening_hours_map: dict[str, str] = Field(default_factory=dict)
    opening_hours_incomplete: bool = False
    opening_hours_notice: str | None = None
    bank_account_holder: FieldValue | None = None
    requested_documents: list[str] = Field(default_factory=list)
    requested_documents_by_option: dict[str, list[str]] = Field(default_factory=dict)


_LABEL_FRAGMENTS: frozenset[str] = frozenset(
    {
        "bearbeiter",
        "bearbeiterin",
        "bearbeiter/in",
        "bearbeterin",
        "auskunft",
        "erteilt",
        "telefon",
        "telefax",
        "fax",
        "e-mail",
        "email",
        "datum",
        "aktenzeichen",
        "dienstgebäude",
        "öffnungszeiten",
        "sprechzeiten",
        "internet",
        "postanschrift",
    }
)


def _is_valid_contact_person(cand: str) -> bool:
    """Validate person candidate: salutation or >=2 capitalized tokens (>=3 chars), no junk."""
    s = re.sub(r"\s+", " ", cand).strip(" :|-")
    if not s or len(s) < 3:
        return False
    # Reject punctuation-led or slash fragments (e.g. "/lin", "- 123")
    if not s[0].isalpha():
        return False
    letters_only = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", s)
    if len(letters_only) < 3:
        return False
    tokens = [t.strip(".,;:/-") for t in s.split() if t.strip(".,;:/-")]
    if not tokens:
        return False
    if any(t.lower() in _LABEL_FRAGMENTS for t in tokens):
        return False
    # Reject organization/authority/city titles when checking un-saluted two-word candidates
    if re.search(
        r"(?:amt\b|kreis\b|stadt|behörde|gmbh|ag\b|bank\b|kasse\b|gericht\b|zentrum\b|stelle\b)",
        s,
        re.I,
    ):
        return False
    if re.match(r"^(?:Herr|Frau|Dr\.?|Prof\.?)\b", tokens[0], re.I):
        rest = [t for t in tokens[1:] if len(t) >= 2 and any(c.isalpha() for c in t)]
        return len(rest) >= 1 and rest[0][0].isupper()
    cap_tokens = [
        t for t in tokens if len(t) >= 3 and t[0].isupper() and t.replace("-", "").isalpha()
    ]
    return len(cap_tokens) >= 2


def _parse_and_validate_opening_hours(
    raw_hours: str,
) -> tuple[str, dict[str, str], bool, str | None]:
    """Parse case-insensitive weekday schedule and flag missing Mo-Fr weekdays."""
    if "[opening hours unclear" in raw_hours.lower():
        return "[opening hours unclear in scan]", {}, True, "Opening hours unclear in scan."

    txt = re.sub(r"\s+", " ", raw_hours).strip(" ,;:")
    txt = txt.replace("–", "-").replace("—", "-")
    txt = re.sub(r"\b(\d):(\d{2})\b", r"0\1:\2", txt)
    txt = re.sub(r"\s*-\s*", "-", txt)
    txt = re.sub(r"\s*Uhr\b", "", txt, flags=re.I)
    txt = re.sub(r":\s*(?=\d{2}:\d{2})", " ", txt)
    # Split only when a time/hour token precedes comma + weekday continuation
    txt = re.sub(r"(?<=\d{2}:\d{2}),\s*(?=Mi\b)", "; ", txt, flags=re.I)
    txt = re.sub(r"\s+und\s+(?=Termine\b)", "; ", txt, flags=re.I)
    txt = txt.strip()

    weekdays = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
    canon_day = {d.lower(): d for d in weekdays}
    day_map: dict[str, str] = {}

    # Expand explicit weekday ranges (e.g. "Mo-Fr 08:00-12:00")
    for rm in re.finditer(
        r"\b(Mo|Di|Mi|Do|Fr|Sa|So)\s*-\s*(Mo|Di|Mi|Do|Fr|Sa|So)\b[^;0-9]*(\d{2}:\d{2}-\d{2}:\d{2})",
        txt,
        re.I,
    ):
        d1 = canon_day[rm.group(1).lower()]
        d2 = canon_day[rm.group(2).lower()]
        i1, i2 = weekdays.index(d1), weekdays.index(d2)
        if i1 <= i2:
            for d in weekdays[i1 : i2 + 1]:
                day_map[d] = rm.group(3)

    # Parse day lists or single-day entries followed by a time range or status
    for seg in re.split(r"[;]+", txt):
        seg_s = seg.strip()
        if not seg_s:
            continue
        tm = re.search(r"(\d{2}:\d{2}-\d{2}:\d{2}|geschlossen|nach\s+vereinbarung)", seg_s, re.I)
        if not tm:
            continue
        val_part = tm.group(1)
        prefix = seg_s[: tm.start()]
        found_days = re.findall(r"\b(Mo|Di|Mi|Do|Fr|Sa|So)\b", prefix, re.I)
        for fd in found_days:
            day_map.setdefault(canon_day[fd.lower()], val_part)

    workdays = ("Mo", "Di", "Mi", "Do", "Fr")
    missing_days = [d for d in workdays if d not in day_map]
    incomplete = bool(day_map) and len(missing_days) > 0
    notice: str | None = None
    display = txt
    if incomplete:
        joined_missing = ", ".join(missing_days)
        notice = f"weekday {joined_missing} not listed; a line may be missing in the scan"
        if "(possibly incomplete)" not in display.lower():
            display = f"{display} (possibly incomplete)"
    return display, day_map, incomplete, notice


def _normalize_opening_hours(raw_hours: str) -> str:
    display, _map, _inc, _notice = _parse_and_validate_opening_hours(raw_hours)
    return display


def _find_matching_line_id(lines: list[OcrLine], value: str) -> str | None:
    if not value:
        return None
    norm_v = re.sub(r"\s+", " ", value.strip().lower())
    for ln in lines:
        if norm_v in re.sub(r"\s+", " ", ln.text.lower()):
            return ln.line_id
    head = norm_v.split()[0] if norm_v.split() else ""
    if head and len(head) >= 4:
        for ln in lines:
            if head in ln.text.lower():
                return ln.line_id
    return None


def _extract_requested_docs_polarity(
    lines: list[OcrLine],
    cues: list[tuple[str, str]],
) -> tuple[list[str], dict[str, list[str]]]:
    """Extract requested docs skipping negated clauses/constraints & grouping Option A/B."""
    reg = load_config_registry()
    neg_tokens = [
        str(t).lower()
        for t in reg.phrases.get(
            "negation_tokens",
            ["nicht", "kein", "keine", "keinen", "ohne", "nicht anerkannt", "nicht zulässig"],
        )
    ]
    full_text = " ".join(ln.text.strip() for ln in lines if ln.text.strip())
    sentences = re.split(r"(?<=[.!?])\s+", full_text)

    flat_docs: list[str] = []
    by_option: dict[str, list[str]] = {}
    excluded_cues: set[str] = set()

    # Pass 1: identify any cue occurring in a negated/prohibited sentence -> never request it!
    positive_clauses: list[tuple[str, str]] = []
    for sent in sentences:
        low_s = sent.lower()
        is_neg = any(re.search(rf"\b{re.escape(nt)}\b", low_s) for nt in neg_tokens)
        if is_neg:
            for cue, _lbl in cues:
                if cue in low_s:
                    excluded_cues.add(cue)
            continue
        eo = re.search(r"\bentweder\s+(.+?)\s+oder\s+(.+)$", sent, re.I)
        if eo:
            positive_clauses.append(("Option A", eo.group(1)))
            positive_clauses.append(("Option B", eo.group(2)))
        else:
            positive_clauses.append(("General", sent))

    for opt_name, clause in positive_clauses:
        low_c = clause.lower()
        for cue, label in cues:
            if cue in excluded_cues:
                continue
            if cue in low_c:
                if label not in flat_docs:
                    flat_docs.append(label)
                bucket = by_option.setdefault(opt_name, [])
                if label not in bucket:
                    bucket.append(label)

    return flat_docs, by_option


def extract_parties_and_contacts(
    lines: list[OcrLine],
    *,
    key_values: dict[str, str] | None = None,
) -> PartiesBundle:
    """Extract letterhead/bank-block sender, address-window recipient, contact, hours & docs."""
    bundle = PartiesBundle()
    kv = {k.lower(): v for k, v in (key_values or {}).items()}

    # Prefer validated KV-box contact person (with nearby fallback search) and opening hours
    for ck in ("bearbeiter/in", "bearbeiter", "auskunft erteilt"):
        if ck in kv and kv[ck].strip():
            val = re.split(r"\b(?:Telefon|Telefax|Fax|E-Mail)\b", kv[ck], flags=re.I)[0].strip(
                " :|-"
            )
            if _is_valid_contact_person(val):
                lid = _find_matching_line_id(lines, val) or (lines[0].line_id if lines else None)
                bundle.contact_person = FieldValue(
                    value=val,
                    line_id=lid,
                    validators_passed=["kv_contact_person", "contact_person_validated"],
                )
                break

    if "öffnungszeiten" in kv and kv["öffnungszeiten"].strip():
        disp_h, h_map, h_inc, h_notice = _parse_and_validate_opening_hours(kv["öffnungszeiten"])
        lid_h = _find_matching_line_id(lines, "öffnungszeiten") or (
            lines[0].line_id if lines else None
        )
        bundle.opening_hours = FieldValue(
            value=disp_h,
            line_id=lid_h,
            validators_passed=["kv_opening_hours"],
        )
        bundle.opening_hours_map = h_map
        bundle.opening_hours_incomplete = h_inc
        bundle.opening_hours_notice = h_notice

    # 1. Contact person, Bank Empfänger/Kontoinhaber, Dienstgebäude, Öffnungszeiten
    for idx, line in enumerate(lines):
        if bundle.contact_person is None:
            am = _AUSKUNFT_RE.search(line.text)
            if am:
                cval = re.split(r"\b(?:Telefon|Telefax|Fax|E-Mail)\b", am.group(1), flags=re.I)[
                    0
                ].strip(" :|-")
                if _is_valid_contact_person(cval):
                    bundle.contact_person = FieldValue(
                        value=cval,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=[
                            "auskunft_or_bearbeiter_label",
                            "contact_person_validated",
                        ],
                    )
                else:
                    # Search nearby lines in the info block when paired value fails validation
                    for n_idx in range(max(0, idx - 1), min(len(lines), idx + 3)):
                        for part in lines[n_idx].text.split("|"):
                            cand_p = re.split(
                                r"\b(?:Telefon|Telefax|Fax|E-Mail)\b", part, flags=re.I
                            )[0].strip(" :|-")
                            if _is_valid_contact_person(cand_p):
                                bundle.contact_person = FieldValue(
                                    value=cand_p,
                                    line_id=lines[n_idx].line_id,
                                    confidence=lines[n_idx].confidence,
                                    status=status_from_confidence(lines[n_idx].confidence),
                                    validators_passed=[
                                        "nearby_contact_person_search",
                                        "contact_person_validated",
                                    ],
                                )
                                break
                        if bundle.contact_person is not None:
                            break
        if bundle.bank_account_holder is None:
            km = _KONTOINHABER_RE.search(line.text)
            if km:
                bundle.bank_account_holder = FieldValue(
                    value=km.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["kontoinhaber_label"],
                )
        if bundle.office_address is None:
            dm = _DIENSTGEBAEUDE_RE.search(line.text)
            if dm:
                raw_addr = dm.group(1).strip()
                # Normalize PLZ-first address -> street first
                plz_m = re.match(r"^(\d{5}\s+[A-Za-zÄÖÜäöüß\-]+),\s*(.+)$", raw_addr)
                norm_addr = (
                    f"{plz_m.group(2).strip()}, {plz_m.group(1).strip()}" if plz_m else raw_addr
                )
                bundle.office_address = FieldValue(
                    value=norm_addr,
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["dienstgebaeude_label"],
                )
        if bundle.opening_hours is None:
            hm = _HOURS_LABEL_RE.search(line.text)
            if hm:
                chunks = [hm.group(1).strip()]
                if idx + 1 < len(lines) and (
                    re.search(r"\d{1,2}:\d{2}|Termine", lines[idx + 1].text, re.I)
                    and not re.search(r"Datum|Telefon|Fax|E-Mail", lines[idx + 1].text, re.I)
                ):
                    chunks.append(lines[idx + 1].text.strip())
                    if idx + 2 < len(lines) and "termine" in lines[idx + 2].text.lower():
                        chunks.append(lines[idx + 2].text.strip())
                disp_h, h_map, h_inc, h_notice = _parse_and_validate_opening_hours(" ".join(chunks))
                bundle.opening_hours = FieldValue(
                    value=disp_h,
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["opening_hours_label"],
                )
                bundle.opening_hours_map = h_map
                bundle.opening_hours_incomplete = h_inc
                bundle.opening_hours_notice = h_notice
        if bundle.sender is None:
            em = _EMPFAENGER_RE.search(line.text)
            if em:
                bundle.sender = FieldValue(
                    value=em.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["bank_empfaenger"],
                )

    # 2. Prefer top letterhead authority name (skipping Postfach / contact lines)
    for line in lines[:12]:
        clean_head = line.text.split("|")[0].strip()
        low_head = clean_head.lower()
        if "postfach" in low_head or re.match(r"^(?:e-?mail|telefon|telefax|fax|http)", low_head):
            continue
        if any(
            k in low_head
            for k in ("landratsamt", "finanzamt", "amtsgericht", "stadtverwaltung", "jobcenter")
        ):
            bundle.sender = FieldValue(
                value=clean_head,
                line_id=line.line_id,
                confidence=line.confidence,
                status=status_from_confidence(line.confidence),
                validators_passed=["authority_letterhead"],
            )
            break

    if bundle.sender is None or "authority_letterhead" not in bundle.sender.validators_passed:
        for line in lines[:8]:
            clean_head = line.text.split("|")[0].strip()
            low_head = clean_head.lower()
            if "postfach" in low_head or re.match(
                r"^(?:e-?mail|telefon|telefax|fax|http)", low_head
            ):
                continue
            for kw in _authority_keywords_from_registry():
                if kw.lower() in low_head:
                    if len(clean_head) >= 4:
                        bundle.sender = FieldValue(
                            value=clean_head,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            status=status_from_confidence(line.confidence),
                            validators_passed=["authority_letterhead"],
                        )
                    break
            if (
                bundle.sender is not None
                and "authority_letterhead" in bundle.sender.validators_passed
            ):
                break

    if bundle.sender is None:
        _corp_form_re = re.compile(
            r"\b(?:GmbH\s*&\s*Co\.?\s*KG|gGmbH|GmbH|mbH|UG\s*\(haftungsbeschränkt\)|"
            r"AG|KG|eG|OHG|K\.?d\.?ö\.?R\.?|A\.?ö\.?R\.?|e\.?\s*V\.?)\b"
        )
        _corp_skip = (
            "postfach",
            "p.o. box",
            "e-mail",
            "telefon",
            "telefax",
            "phone",
            "fax",
            "http",
            "www.",
            "managing director",
            "geschäftsführer",
            "vorstand",
            "aufsichtsrat",
            "handelsregister",
            "registergericht",
            "ust-id",
            "amtsgericht",
            "iban",
            "bic",
            "vs.",
            "gegen ",
            "creditor",
            "gläubiger",
            "on behalf of",
            "im auftrag",
            "c/o",
        )
        for line in lines[:15]:
            raw_head = line.text.strip()
            low_raw = raw_head.lower()
            if any(sk in low_raw for sk in _corp_skip):
                continue
            if len(raw_head.split()) > 10 or raw_head.endswith("."):
                continue
            parts = [p.strip() for p in re.split(r"[|·•]", raw_head) if p.strip()]
            cand = next((p for p in parts if _corp_form_re.search(p)), None)
            if cand and len(cand) >= 4:
                bundle.sender = FieldValue(
                    value=cand,
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["corporate_letterhead"],
                )
                break

    # Multi-line office assembly (Straßenverkehrsamt, Fahrzeugzulassungen, etc.)
    office_parts: list[str] = []
    for line in lines[:12]:
        low = line.text.lower()
        if any(
            sub in low
            for sub in (
                "rechtsamt",
                "straßenverkehrsamt",
                "bußgeldstelle",
                "fahrzeugzulassung",
                "zulassungsbehörde",
            )
        ):
            part = re.sub(r"^\d+\.\d+\s*", "", line.text.strip()) if False else line.text.strip()
            if part and part not in office_parts:
                office_parts.append(part)
    if office_parts:
        if bundle.office_address and str(bundle.office_address.value) not in ", ".join(
            office_parts
        ):
            office_parts.append(str(bundle.office_address.value))
        bundle.office = FieldValue(
            value=", ".join(office_parts),
            line_id=lines[0].line_id if lines else None,
            validators_passed=["office_header"],
        )

    # 3. Recipient from left-column address window after Herr/Frau (skip info_block)
    contact_val_low = (
        str(bundle.contact_person.value).strip().lower() if bundle.contact_person else ""
    )
    max_x = max(
        (float(p[0]) for ln in lines for p in (ln.polygon or []) if len(p) >= 2),
        default=0.0,
    )
    for idx, line in enumerate(lines):
        if line.block_id == "info_block":
            continue
        if max_x > 0.0 and line.polygon:
            lx0 = min(float(p[0]) for p in line.polygon if len(p) >= 2)
            if lx0 >= max_x * 0.45:
                continue
        if contact_val_low and contact_val_low in line.text.lower():
            continue
        rm = _RECIPIENT_TITLE_RE.match(line.text)
        if rm and idx + 1 < len(lines):
            inline_name = rm.group(1).strip()
            name_lines: list[str] = [inline_name] if inline_name else []
            addr_lines: list[str] = []
            for j in range(idx + 1, min(idx + 5, len(lines))):
                cand = lines[j].text.split("|")[0].strip()
                if not cand:
                    continue
                if _PLZ_CITY_RE.search(cand) or any(ch.isdigit() for ch in cand):
                    addr_lines.append(cand)
                    if _PLZ_CITY_RE.search(cand):
                        break
                elif not name_lines or (
                    len(name_lines) == 1 and len(cand.split()) <= 2 and not addr_lines
                ):
                    name_lines.append(cand)
                else:
                    addr_lines.append(cand)
            if name_lines:
                bundle.recipient = FieldValue(
                    value=" ".join(name_lines).strip(),
                    line_id=lines[idx + (0 if inline_name else 1)].line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["address_window_recipient"],
                )
            if addr_lines:
                bundle.recipient_address = FieldValue(
                    value=", ".join(addr_lines).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["address_window_plz"],
                )
            break

    if bundle.recipient is None:
        for line in lines:
            sm = _SALUTATION_RE.search(line.text)
            if sm:
                bundle.recipient = FieldValue(
                    value=sm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["salutation_fallback"],
                )
                break

    cues = _doc_request_cues_from_registry() or _DOC_REQUEST_MAP
    flat_docs, by_opt = _extract_requested_docs_polarity(lines, cues)
    bundle.requested_documents = flat_docs
    bundle.requested_documents_by_option = by_opt

    return bundle
