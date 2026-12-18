"""Phase 7 Synthetic German Correspondence Generator, Phone-Photo Degrader & OCR Fuzzer."""

from __future__ import annotations

import io
import random
from datetime import date, timedelta
from typing import Any

import cv2
import numpy as np
from app.services.config_registry import load_config_registry
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field


class SyntheticExpected(BaseModel):
    """Ground truth fields generated alongside each synthetic German letter."""

    doc_type: str
    sender: str
    recipient: str
    iban: str | None = None
    amount_eur: float | None = None
    money_direction: str = "pay"
    due_date_iso: str | None = None
    deadline_role: str | None = None
    reference_number: str | None = None
    pin: str | None = None
    is_hard_case: bool = False
    hard_case_tag: str | None = None


class SyntheticSample(BaseModel):
    """Single generated synthetic German letter with OCR text and ground truth."""

    sample_id: str
    text: str
    expected: SyntheticExpected
    tags: list[str] = Field(default_factory=list)


_CITIES = [
    ("10115", "Nordstadt"),
    ("20095", "Hafenberg"),
    ("50667", "Rheinburg"),
    ("80331", "Alpenblick"),
    ("04109", "Lindenau"),
    ("60311", "Mainfeld"),
    ("90402", "Frankenort"),
    ("28195", "Weserhausen"),
]
_STREETS = ["Bahnhofstraße 14", "Marktplatz 8", "Gartenweg 22", "Kirchgasse 5", "Schulstraße 31"]
_PERSONS = [
    ("Herr", "Max Mustermann"),
    ("Frau", "Erika Beispiel"),
    ("Herr", "Lukas Testmann"),
    ("Frau", "Clara Musterfrau"),
    ("Herr", "Jonas Proband"),
]
_BANKS = [
    ("Musterbank Nord", "MUBADEFFXXX"),
    ("Beispielsparkasse", "BESPDE66XXX"),
    ("Stadtbank Süd", "STBKDE77XXX"),
    ("Landesbank Mitte", "LBMTDE55XXX"),
]


def construct_valid_de_iban(rng: random.Random) -> str:
    """Build a mathematically valid 22-character German IBAN (ISO 13616 mod-97 == 1)."""
    bban = "".join(str(rng.randint(0, 9)) for _ in range(18))
    rearranged = f"{bban}DE00"
    expanded = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    chk = 98 - (int(expanded) % 97)
    return f"DE{chk:02d}{bban}"


def fuzz_ocr_noise(text: str, *, seed: int = 0, word_rate: float = 0.04) -> str:
    """Inject realistic German OCR errors into prose words while leaving protected IDs testable."""
    rng = random.Random(seed)
    out_lines: list[str] = []
    for line in text.splitlines():
        tokens = line.split(" ")
        new_tokens: list[str] = []
        for tok in tokens:
            if (
                any(c.isdigit() for c in tok)
                or "@" in tok
                or "http" in tok
                or len(tok) < 5
                or rng.random() > word_rate
            ):
                new_tokens.append(tok)
                continue
            fuzzed = tok
            if "ß" in fuzzed and rng.random() < 0.7:
                fuzzed = fuzzed.replace("ß", "B", 1)
            elif "m" in fuzzed and rng.random() < 0.5:
                fuzzed = fuzzed.replace("m", "rn", 1)
            new_tokens.append(fuzzed)
        out_lines.append(" ".join(new_tokens))
    return "\n".join(out_lines)


def render_degraded_phone_photo(text: str, *, seed: int = 0) -> bytes:
    """Render DIN 5008 text to PNG and apply realistic skew, shadow, blur, redaction & JPEG."""
    rng = random.Random(seed)
    w, h = 1100, 1500
    img = Image.new("RGB", (w, h), color=(244, 242, 236))
    draw = ImageDraw.Draw(img)

    y = 70
    for idx, line in enumerate(text.splitlines()[:42]):
        draw.text((80, y), line[:105], fill=(20, 22, 26))
        y += 30
        if idx == 12:
            # Occasional solid black redaction box in margin
            draw.rectangle([760, 240, 960, 320], fill=(12, 12, 12))

    # Diagonal paper fold line
    draw.line([(40, 740), (w - 40, 755)], fill=(205, 200, 192), width=3)

    arr = np.array(img)
    # Shadow illumination gradient
    grad = np.tile(np.linspace(0.68, 1.0, w, dtype="float32"), (h, 1))
    arr = np.clip(arr.astype("float32") * grad[:, :, None], 0, 255).astype("uint8")

    # Small phone tilt & mild perspective
    angle = rng.uniform(-2.5, 2.5)
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    arr = cv2.warpAffine(arr, mat, (w, h), borderMode=cv2.BORDER_REPLICATE)
    arr = cv2.GaussianBlur(arr, (3, 3), 0)

    out_pil = Image.fromarray(arr)
    buf = io.BytesIO()
    out_pil.save(buf, format="JPEG", quality=78)
    return buf.getvalue()


def generate_synthetic_corpus(count: int = 520, *, seed: int = 42) -> list[SyntheticSample]:
    """Generate `count` realistic German letters spanning all `/config/doc_types/*.yaml` types."""
    rng = random.Random(seed)
    reg = load_config_registry()
    candidate_ids = sorted(dt for dt in reg.doc_types if dt != "other")
    if not candidate_ids:
        candidate_ids = ["tax_reminder", "fine_hearing", "vehicle_registration", "invoice"]

    samples: list[SyntheticSample] = []
    base_today = date(2026, 10, 1)

    for idx in range(count):
        doc_id = candidate_ids[idx % len(candidate_ids)]
        cfg = reg.doc_types[doc_id]
        plz, city = _CITIES[idx % len(_CITIES)]
        street = _STREETS[idx % len(_STREETS)]
        salut, person = _PERSONS[idx % len(_PERSONS)]
        bank_name, bic = _BANKS[idx % len(_BANKS)]
        iban = construct_valid_de_iban(rng)

        letter_d = base_today + timedelta(days=rng.randint(0, 20))
        due_d = letter_d + timedelta(days=rng.randint(10, 35))
        due_str = due_d.strftime("%d.%m.%Y")
        letter_str = letter_d.strftime("%d.%m.%Y")

        ref_id = f"AZ-{rng.randint(1000, 9999)}/{rng.randint(10, 99)}"
        amt = round(rng.uniform(45.0, 1450.0), 2)
        amt_str = f"{amt:.2f}".replace(".", ",") + " EUR"

        # Inject distinctive weighted keywords from doc_type YAML so synthetic test covers all types
        top_terms = [t.term for t in cfg.match.any[:4] if len(t.term) >= 3]
        domain_banner = " | ".join(top_terms) if top_terms else cfg.label

        # Determine realistic hard-case variant every 8th letter
        hard_tag: str | None = None
        is_hard = False
        if idx % 10 == 3:
            hard_tag = "refund_direction"
            is_hard = True
        elif idx % 10 == 5:
            hard_tag = "split_eur_ct_table"
            is_hard = True
        elif idx % 10 == 7:
            hard_tag = "no_deadline_info"
            is_hard = True
        elif idx % 10 == 9:
            hard_tag = "multipage_footer_junk"
            is_hard = True

        sender_org = f"Stadtverwaltung {city}"
        if "Finanzamt" in domain_banner or doc_id.startswith("tax_"):
            sender_org = f"Finanzamt {city}"
        elif "Jobcenter" in domain_banner or doc_id == "jobcenter_notice":
            sender_org = f"Jobcenter {city}"
        elif (
            "Amtsgericht" in domain_banner
            or doc_id.startswith("court_")
            or "Mahngericht" in domain_banner
            or doc_id == "bailiff_notice"
        ):
            sender_org = f"Amtsgericht {city}"
        elif "Stadtwerke" in domain_banner or doc_id == "utility_bill":
            sender_org = f"Stadtwerke {city}"
        elif "Ausländer" in domain_banner or doc_id in (
            "immigration_authority",
            "residence_permit",
            "immigration_appointment",
            "fiktionsbescheinigung",
            "naturalization_bamf",
        ):
            sender_org = f"Ausländerbehörde {city}"
        elif doc_id in ("health_contribution", "health_reminder", "family_insurance"):
            sender_org = f"Krankenkasse {city}"
        elif doc_id == "pension_insurance":
            sender_org = "Deutsche Rentenversicherung"
        elif doc_id == "broadcasting_fee":
            sender_org = "Beitragsservice ARD ZDF Deutschlandradio"
        elif doc_id == "collection_letter":
            sender_org = f"Nord Inkasso GmbH {city}"
        elif doc_id in ("vehicle_tax", "customs_notice"):
            sender_org = f"Hauptzollamt {city}"
        elif doc_id in (
            "vehicle_registration",
            "vehicle_deregistration",
            "fine_hearing",
            "fine_notice",
            "driving_ban",
            "witness_questionnaire",
            "traffic_warning",
        ):
            sender_org = f"Landratsamt {city}"

        elif doc_id == "employment_agency":
            sender_org = f"Agentur für Arbeit {city}"

        # Make invoice clearly distinct from reminders & collection
        if doc_id == "invoice":
            domain_banner = "Rechnung | Rechnungsnummer | Rechnungsbetrag | Zahlungsziel"
        pin_val = str(rng.randint(100000, 999999)) if doc_id == "fine_hearing" else None
        extra_lines: list[str] = []
        exp_amt: float | None = amt
        exp_dir = "pay"
        exp_due_iso: str | None = due_str_iso(due_d)
        exp_dl_role: str | None = "compliance_deadline"

        if doc_id in (
            "tax_reminder",
            "invoice",
            "collection_letter",
            "broadcasting_fee",
            "health_reminder",
            "tax_enforcement",
        ):
            exp_dl_role = "payment_due"
            extra_lines.append(f"Verwendungszweck bei Zahlung: VZ{idx:05d}{rng.randint(10, 99)}")
            if hard_tag == "split_eur_ct_table":
                euros = int(amt)
                cents = int(round((amt - euros) * 100))
                extra_lines.extend(
                    [
                        "Schuldbetrag | EUR | Ct",
                        f"Gesamtbetrag | {euros} | {cents:02d}",
                        f"Fälligkeitstag: {due_str}",
                    ]
                )
            else:
                extra_lines.append(
                    f"Gesamtbetrag: {amt_str} | Fälligkeitstag: {due_str} (zahlbar bis {due_str})"
                )
        elif doc_id in (
            "tax_assessment",
            "fine_notice",
            "court_dunning_order",
            "tax_einspruch_info",
        ):
            exp_dl_role = "objection_deadline"
            extra_lines.append(
                f"Gesamtbetrag: {amt_str}. "
                f"Rechtsbehelfsbelehrung: Einspruch/Widerspruch bis zum {due_str}."
            )
        elif doc_id in ("fine_hearing", "witness_questionnaire"):
            exp_dl_role = "response_deadline"
            exp_amt = None
            extra_lines.append(
                f"Bitte den Anhörungsbogen bis zum {due_str} zurücksenden."
            )
            if pin_val:
                extra_lines.append(f"Portal Login: {ref_id} PIN: {pin_val}")
        elif doc_id in ("immigration_appointment", "bailiff_notice", "court_summons"):
            exp_dl_role = "appointment"
            exp_amt = None
            extra_lines.append(f"Termin am {due_str} um 09:30 Uhr, Zimmer 214.")
        elif hard_tag == "refund_direction":
            exp_dir = "receive"
            exp_amt = None
            exp_due_iso = None
            exp_dl_role = None
            extra_lines.append(
                f"Abrechnung ergibt ein Guthaben: Erstattung {amt_str} auf Ihr Konto."
            )
        elif hard_tag == "no_deadline_info" or doc_id in (
            "marketing_spam",
            "residence_certificate",
            "pension_insurance",
        ):
            exp_amt = None
            exp_due_iso = None
            exp_dl_role = None
            extra_lines.append("Dies ist eine allgemeine Mitteilung zu Ihren Unterlagen.")
        else:
            extra_lines.append(
                f"Betrag: {amt_str}. Bitte erledigen Sie dies bis zum {due_str}."
            )

        lines = [
            f"{sender_org}",
            f"Dienstgebäude: {street}, {plz} {city}",
            f"Datum: {letter_str}",
            f"Aktenzeichen: {ref_id}",
            f"{salut}",
            f"{person}",
            f"{street}",
            f"{plz} {city}",
            f"Betreff: {domain_banner}",
            f"Sehr geehrte(r) {person},",
            *extra_lines,
        ]
        if exp_amt is not None:
            lines.append(f"Bankverbindung: {bank_name} IBAN {iban} BIC {bic}")
        if hard_tag == "multipage_footer_junk":
            lines.extend(
                ["15.10.2026, 11:20 file:///C:/temp/print.pdf", "Bitte Rückseite beachten!"]
            )

        body_txt = "\n".join(lines)
        samples.append(
            SyntheticSample(
                sample_id=f"syn_{idx:04d}_{doc_id}",
                text=body_txt,
                expected=SyntheticExpected(
                    doc_type=doc_id,
                    sender=sender_org,
                    recipient=person,
                    iban=iban if exp_amt is not None else None,
                    amount_eur=exp_amt,
                    money_direction=exp_dir,
                    due_date_iso=exp_due_iso,
                    deadline_role=exp_dl_role,
                    reference_number=ref_id,
                    pin=pin_val,
                    is_hard_case=is_hard,
                    hard_case_tag=hard_tag,
                ),
                tags=[doc_id, *([hard_tag] if hard_tag else [])],
            )
        )
    return samples


def due_str_iso(d_obj: date) -> str:
    return d_obj.isoformat()


def serialize_benchmark_stats(values: list[dict[str, Any]]) -> dict[str, float]:
    if not values:
        return {}
    keys = values[0].keys()
    return {
        k: round(sum(float(v[k]) for v in values) / len(values), 4)
        for k in keys
        if isinstance(values[0][k], (int, float))
    }
