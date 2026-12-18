"""Deterministic extractor for vehicle plates, speeds, law citations, contacts & portals."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.schemas.document import LabeledPhone
from app.services.config_registry import load_config_registry
from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

_PLATE_RE = re.compile(
    r"(?:(?:amtl\.\s*|Kfz-)?Kennzeichen\s*[:#]?\s*)?"
    r"\b([A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4})\b"
)
_SPEED_LIMIT_RE = re.compile(
    r"Zulässige\s+Geschwindigkeit(?:\s*\|\s*)?\s*[:#]?(?:\s*\|\s*)?\s*(\d{2,3})\s*km/h", re.I
)
_SPEED_MEASURED_RE = re.compile(
    r"Festgestellte\s+Geschwindigkeit[^:\d\n]{0,35}[:#]?(?:\s*\|\s*)?\s*(\d{2,3})\s*km/h", re.I
)
_SPEED_OVER_RE = re.compile(r"überschritten.{0,120}?\bum\s+(\d{1,3})\s*km/h", re.I)
_EVIDENCE_RE = re.compile(r"Beweismittel\s*[:#]?(?:\s*\|\s*)?\s*([^|\n]+)", re.I)
_WITNESS_RE = re.compile(r"Zeuge\s*[:#]?(?:\s*\|\s*)?\s*([^|\n]+)", re.I)
_OFFENCE_LOC_RE = re.compile(
    r"\bam\s+\d{1,2}\.\d{1,2}\.\d{4}\s+um\s+(\d{1,2}:\d{2})\s+Uhr\s+in\s+([^\n]+?)\s+als\s+Führer",
    re.I,
)
_CITATION_RE = re.compile(
    r"(?:(?:§|Art\.?)\s*\d+\s*[a-z]?(?:\s+Abs\.\s*\d+(?:,\s*\d+)*(?:\s+Satz\s*\d+)?"
    r"(?:\s+Nr\.\s*\d+)?(?:\s+i\.?V\.?m\.?\s+Anlage\s+\d+)?)?"
    r"(?:\s+(?:StVO|StVG|OWiG|StPO|StGB|AO|EStG|UStG|BGB|ZPO|HGB|GewO|KSchG|AufenthG|"
    r"AsylG|StAG|VwGO|VwVfG|PflVG|VVG|BMG|KfzStG|TKG|UWG|RBStV|DSGVO|BAföG|WoGG|"
    r"SGB\s*[IVX]+))?|"
    r"\b\d+\.\d+(?:\.\d+)*\s+BKatV?\b)"
)
_PHONE_RE = re.compile(
    r"(?:Telefon(?:-Zentrale)?|Tel\.?-?Nr\.?|Tel\.?|Service(?:-|\s+)?(?:Telefon|Telephone|Phone|Hotline)|"
    r"Telephone|Phone|Hotline)\s*[:#]?(?:\s*\|\s*)?\s*([+\d][\d\s\-/()]{5,24}\d)",
    re.I,
)
_FAX_RE = re.compile(
    r"(?:Telefax|Fax(?:-Zentrale|\s*No\.?)?)\s*[:#]?(?:\s*\|\s*)?\s*([+\d][\d\s\-/()]{5,24}\d)",
    re.I,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(
    r"(?:https?://[^\s<>\"')]+|\bwww\.[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?:/[^\s<>\"')]*)?)"
)
_LOGIN_RE = re.compile(r"Login\s*[:#]?(?:\s*\|\s*)?\s*([A-Za-z0-9.\-/]{3,40})", re.I)
_PIN_RE = re.compile(r"\bPIN\s*[:#]?(?:\s*\|\s*)?\s*([A-Za-z0-9]{4,16})\b", re.I)


class PortalFact(BaseModel):
    """Extracted online response portal with raw and masked PIN."""

    url: str
    login: str | None = None
    pin_raw: str | None = None
    pin_masked: str | None = None
    line_id: str | None = None


class TrafficAndCitationsBundle(BaseModel):
    """Extracted plates, speed metrics, law citations, contacts, repaired emails & portals."""

    vehicle_plates: list[FieldValue] = Field(default_factory=list)
    speed_limit_kmh: FieldValue | None = None
    speed_measured_kmh: FieldValue | None = None
    speed_over_kmh: FieldValue | None = None
    offence_time: FieldValue | None = None
    offence_location: FieldValue | None = None
    evidence: FieldValue | None = None
    witness: FieldValue | None = None
    citations: list[FieldValue] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    labeled_phones: list[LabeledPhone] = Field(default_factory=list)
    faxes: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    email_repairs: list[tuple[str, str, str]] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    portals: list[PortalFact] = Field(default_factory=list)


def normalize_german_phone(raw: str) -> str:
    """Normalize local/spaced German telephone number into canonical `+49 area ext-sub` form."""
    s = re.sub(r"[()]+", " ", raw.strip())
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"\s+", " ", s)
    if s.startswith("0049"):
        s = "+49" + s[4:]
    elif s.startswith("0") and not s.startswith("00"):
        s = "+49 " + s[1:].lstrip()
    m = re.match(r"^\+49\s*(\d{3,5})[- ](\d{2,5})[- ](\d{1,6})$", s)
    if m:
        return f"+49 {m.group(1)} {m.group(2)}-{m.group(3)}"
    m2 = re.match(r"^\+49\s*(\d{3,5})(\d{5,8})$", s)
    if m2:
        return f"+49 {m2.group(1)} {m2.group(2)}"
    return s


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for ca in a:
        curr = [prev[0] + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
        prev = curr
    return prev[-1]


def _repair_letter_emails(
    raw_emails: list[str], urls: list[str]
) -> tuple[list[str], list[tuple[str, str, str]]]:
    """Repair OCR typos in email domains using canonical letter domains (edit dist <= 2)."""
    canonical_domains: list[str] = []
    for u in urls:
        host = re.sub(r"^https?://", "", u).split("/")[0].lower()
        host = re.sub(r"^www\.", "", host)
        if "." in host and len(host) >= 5:
            canonical_domains.append(host)
    for em in raw_emails:
        dom = em.split("@", 1)[1]
        if any(em.lower().endswith(d) for d in canonical_domains):
            canonical_domains.append(dom.lower())

    repaired_emails: list[str] = []
    repairs: list[tuple[str, str, str]] = []
    for em in raw_emails:
        local, dom = em.split("@", 1)
        # Generically repair single/double-char OCR drops on German glossary local-part words
        try:
            from app.services.glossary import load_glossary_entries

            if len(local) >= 6 and local.isalpha():
                low_loc = local.lower()
                for entry in load_glossary_entries():
                    cand = entry.term_de.strip()
                    if " " in cand or len(cand) < 6 or not cand.isalpha():
                        continue
                    if (
                        abs(len(cand) - len(low_loc)) <= 2
                        and _levenshtein(low_loc, cand.lower()) <= 2
                        and cand.lower() != low_loc
                        and (
                            cand.lower().endswith(low_loc[-5:])
                            or cand.lower().startswith(low_loc[:5])
                        )
                    ):
                        repaired_em = f"{cand}@{dom}"
                        repairs.append(
                            (em, repaired_em, "email auto-corrected from glossary OCR repair")
                        )
                        local = cand
                        em = repaired_em
                        break
        except Exception:
            pass
        dom_low = dom.lower()
        fixed_em = em
        for target in canonical_domains:
            t_low = target.lower()
            if dom_low == t_low:
                break
            if _levenshtein(dom_low, t_low) <= 2 or dom_low.replace("-", "") == t_low.replace(
                "-", ""
            ):
                fixed_em = f"{local}@{target}"
                repairs.append((em, fixed_em, "email auto-corrected from OCR domain consistency"))
                break
        if fixed_em not in repaired_emails:
            repaired_emails.append(fixed_em)
    return repaired_emails, repairs


def mask_pin(pin: str) -> str:
    """Mask middle characters of an online PIN for UI/reports."""
    clean = pin.strip()
    if len(clean) <= 2:
        return "*" * len(clean)
    return f"{clean[:2]}{'*' * max(2, len(clean) - 4)}{clean[-2:]}"


def extract_traffic_and_citations(lines: list[OcrLine]) -> TrafficAndCitationsBundle:
    """Extract German traffic metrics, statutory law citations, contacts, and online portals."""
    bundle = TrafficAndCitationsBundle()
    seen_plates: set[str] = set()
    seen_cites: set[str] = set()
    full_joined = "\n".join(line.text for line in lines)

    lm_off = _OFFENCE_LOC_RE.search(re.sub(r"\s+", " ", full_joined))
    reg_phrases = load_config_registry().phrases
    intro_cues = [
        str(c)
        for c in reg_phrases.get(
            "phone_intro_cues",
            [
                "unter der Tel.-Nr.",
                "unter der Rufnummer",
                "rufen Sie an",
                "erreichen Sie uns unter",
                "setzen Sie sich bitte unter",
                "call us on",
                "reach us at",
                "by phone at",
                "telephone number",
            ],
        )
    ]
    intro_pat = re.compile(
        r"(?:"
        + "|".join(re.escape(c) for c in intro_cues)
        + r")[^+\d\n]{0,20}([+\d][\d\s\-/()]{5,24}\d)",
        re.I,
    )
    body_contact_nums: dict[str, tuple[str, str]] = {}
    for ln in lines:
        for bm in intro_pat.finditer(ln.text):
            raw_b = bm.group(1).strip()
            norm_b = normalize_german_phone(raw_b)
            body_contact_nums.setdefault(norm_b, (raw_b, ln.line_id))

    if lm_off:
        off_line_id = next(
            (ln.line_id for ln in lines if lm_off.group(1) in ln.text),
            lines[0].line_id if lines else None,
        )
        bundle.offence_time = FieldValue(
            value=lm_off.group(1), line_id=off_line_id, validators_passed=["offence_time"]
        )
        bundle.offence_location = FieldValue(
            value=lm_off.group(2).strip(),
            line_id=off_line_id,
            validators_passed=["offence_location"],
        )

    all_phone_cands: list[LabeledPhone] = []
    seen_num_locations: set[tuple[str, str]] = set()
    bare_num_re = re.compile(
        r"(?<!\d)(\+49[\d\s\-/()]{6,22}\d|0\d{2,4}[\s\-/]+\d{2,5}(?:[\s\-/]+\d{1,6})?)"
    )

    for idx, line in enumerate(lines):
        for pm in _PLATE_RE.finditer(line.text):
            plate = re.sub(r"\s+", " ", pm.group(1)).strip()
            # Filter bank branch words or IBAN country prefixes
            if (
                re.match(r"^[A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}(?:\s+\d{1,4}|\d{2,4})$", plate)
                and not plate.startswith(("DE", "FA", "ZI", "FR "))
                and plate not in seen_plates
            ):
                seen_plates.add(plate)
                bundle.vehicle_plates.append(
                    FieldValue(
                        value=plate,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["german_plate_pattern"],
                    )
                )

        if bundle.speed_limit_kmh is None:
            sl = _SPEED_LIMIT_RE.search(line.text)
            if sl:
                bundle.speed_limit_kmh = FieldValue(
                    value=int(sl.group(1)),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    validators_passed=["speed_limit_kmh"],
                )
        if bundle.speed_measured_kmh is None:
            sm = _SPEED_MEASURED_RE.search(line.text)
            if sm:
                bundle.speed_measured_kmh = FieldValue(
                    value=int(sm.group(1)),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    validators_passed=["speed_measured_kmh"],
                )
        if bundle.speed_over_kmh is None:
            so = _SPEED_OVER_RE.search(line.text)
            if so:
                bundle.speed_over_kmh = FieldValue(
                    value=int(so.group(1)),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    validators_passed=["speed_over_kmh"],
                )
        if bundle.evidence is None:
            em = _EVIDENCE_RE.search(line.text)
            if em:
                bundle.evidence = FieldValue(
                    value=em.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    validators_passed=["evidence_label"],
                )
        if bundle.witness is None:
            wm = _WITNESS_RE.search(line.text)
            if wm:
                bundle.witness = FieldValue(
                    value=wm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    validators_passed=["witness_label"],
                )

        reg = load_config_registry()
        for cm in _CITATION_RE.finditer(line.text):
            cval = re.sub(r"\s+", " ", cm.group(0)).strip(" ;.,")
            if len(cval) >= 3 and cval not in seen_cites and cval not in ("§", "Art.", "Art"):
                seen_cites.add(cval)
                matched_statute = next(
                    (
                        full
                        for abbr, full in reg.statutes.items()
                        if re.search(rf"\b{re.escape(abbr)}\b", cval)
                    ),
                    None,
                )
                vals = ["statutory_citation"]
                if matched_statute:
                    vals.append("statutes_registry_verified")
                bundle.citations.append(
                    FieldValue(
                        value=cval,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=vals,
                        notes=matched_statute,
                    )
                )

        for phm in _PHONE_RE.finditer(line.text):
            raw_num = phm.group(1).strip()
            norm_num = normalize_german_phone(raw_num)
            is_central_sw = "zentrale" in line.text.lower() and (
                norm_num.endswith("-0") or idx > max(len(lines) // 2, 10)
            )
            if is_central_sw:
                role = "switchboard"
                lbl = "Switchboard (Telefon-Zentrale)"
            elif norm_num in body_contact_nums or any(
                c.lower() in line.text.lower() for c in intro_cues
            ):
                role = "contact_phone"
                lbl = "Contact Phone"
            else:
                role = "direct_line" if "durchwahl" in line.text.lower() else "case_officer"
                lbl = "Case Officer Phone"
            seen_num_locations.add((norm_num, line.line_id))
            all_phone_cands.append(
                LabeledPhone(
                    role=role,
                    label=lbl,
                    raw=raw_num,
                    normalized=norm_num,
                    line_id=line.line_id,
                )
            )

        for fxm in _FAX_RE.finditer(line.text):
            raw_fx = fxm.group(1).strip()
            norm_fx = normalize_german_phone(raw_fx)
            is_central_fx = "zentrale" in line.text.lower() or idx > int(len(lines) * 0.72)
            fx_role = "fax_central" if is_central_fx else "fax_case_officer"
            fx_lbl = "Central Fax" if is_central_fx else "Case Officer Fax"
            seen_num_locations.add((norm_fx, line.line_id))
            all_phone_cands.append(
                LabeledPhone(
                    role=fx_role,
                    label=fx_lbl,
                    raw=raw_fx,
                    normalized=norm_fx,
                    line_id=line.line_id,
                )
            )

        # Unlabelled phone/fax numbers default to unknown unless matched to body cue
        # or standing as an international (+49) contact header line beside email/web.
        for bm in bare_num_re.finditer(line.text):
            raw_b = bm.group(1).strip()
            norm_b = normalize_german_phone(raw_b)
            if (norm_b, line.line_id) in seen_num_locations:
                continue
            neighbor_win = " ".join(
                lines[j].text.lower() for j in range(max(0, idx - 2), min(len(lines), idx + 3))
            )
            is_intl_contact = (
                norm_b.startswith("+49")
                and bool(re.match(r"^\s*\+49[\d\s\-/()]{6,22}\d\s*$", line.text))
                and ("@" in neighbor_win or "www." in neighbor_win)
                and "fax" not in line.text.lower()
            )
            if norm_b in body_contact_nums:
                role, lbl = "contact_phone", "Contact Phone"
            elif is_intl_contact:
                role, lbl = "switchboard", "Contact Phone"
            else:
                role, lbl = "unknown", "Unlabelled Number"
            seen_num_locations.add((norm_b, line.line_id))
            all_phone_cands.append(
                LabeledPhone(
                    role=role,
                    label=lbl,
                    raw=raw_b,
                    normalized=norm_b,
                    line_id=line.line_id,
                )
            )

        for e_m in _EMAIL_RE.finditer(line.text):
            bundle.emails.append(e_m.group(0).strip())
        for um in _URL_RE.finditer(line.text):
            bundle.urls.append(um.group(0).rstrip(".,;)"))

    # Also register any body-cued phone not caught cleanly by _PHONE_RE
    for norm_b, (raw_b, b_lid) in body_contact_nums.items():
        if not any(c.normalized == norm_b and c.role == "contact_phone" for c in all_phone_cands):
            all_phone_cands.insert(
                0,
                LabeledPhone(
                    role="contact_phone",
                    label="Contact Phone",
                    raw=raw_b,
                    normalized=norm_b,
                    line_id=b_lid,
                ),
            )

    # Deduplicate so NO two numbers share the same role label; keep `unknown` out of bundle.phones
    by_role: dict[str, LabeledPhone] = {}
    role_priority = (
        "contact_phone",
        "direct_line",
        "case_officer",
        "switchboard",
        "fax_case_officer",
        "fax_central",
        "fax",
        "unknown",
    )
    for cand in all_phone_cands:
        if cand.role not in by_role:
            by_role[cand.role] = cand

    bundle.labeled_phones = [by_role[r] for r in role_priority if r in by_role]
    bundle.phones = [
        lp.normalized
        for lp in bundle.labeled_phones
        if lp.role in ("contact_phone", "direct_line", "case_officer", "switchboard")
    ]
    bundle.faxes = [
        lp.normalized
        for lp in bundle.labeled_phones
        if lp.role in ("fax_case_officer", "fax_central", "fax")
    ]
    bundle.urls = list(dict.fromkeys(bundle.urls))
    repaired_emails, email_repairs = _repair_letter_emails(
        list(dict.fromkeys(bundle.emails)), bundle.urls
    )
    bundle.emails = repaired_emails
    bundle.email_repairs = email_repairs

    login_m = _LOGIN_RE.search(full_joined)
    pin_m = _PIN_RE.search(full_joined)
    if bundle.urls:
        portal_urls = [u for u in bundle.urls if any(k in u.lower() for k in ("portal", "oaweb"))]
        chosen = portal_urls[0] if portal_urls else (bundle.urls[0] if login_m else "")
        if chosen:
            portal_lid = next(
                (ln.line_id for ln in lines if chosen in ln.text),
                lines[0].line_id if lines else None,
            )
            pin_raw = pin_m.group(1).strip() if pin_m else None
            bundle.portals.append(
                PortalFact(
                    url=chosen,
                    login=login_m.group(1).strip() if login_m else None,
                    pin_raw=pin_raw,
                    pin_masked=mask_pin(pin_raw) if pin_raw else None,
                    line_id=portal_lid,
                )
            )
    return bundle
