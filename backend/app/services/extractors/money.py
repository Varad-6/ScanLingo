"""Deterministic German currency/EUR|Ct parser, total reconciliation & AO §240 late-fee audit."""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

MoneyRole = Literal[
    "Schuldbetrag",
    "Säumniszuschlag",
    "Gesamtbetrag",
    "Mahngebühr",
    "Bußgeld",
    "Verwarnungsgeld",
    "Gebühren_Auslagen",
    "refund_credit",
    "back_payment",
    "advance",
    "monthly_rate",
    "deposit",
    "other",
]
MoneyDirection = Literal["pay", "receive", "info"]

_EXPLICIT_MONEY_RE = re.compile(
    r"(?:(EUR|€|CHF|USD|GBP|Euro)\s*"
    r"(-?\d{1,3}(?:\.\d{3})+,\d{2}(?!\d)|-?\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)|"
    r"-?\d+,\d{2}(?!\d)|-?\d+\.\d{2}(?!\d))(-?)|"
    r"(-?\d{1,3}(?:\.\d{3})+,\d{2}(?!\d)|-?\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)|"
    r"-?\d+,\d{2}(?!\d)|-?\d+\.\d{2}(?!\d))(-?)\s*"
    r"(EUR|€|Euro|CHF|USD|GBP))"
    r"(?:\s*(Soll|Haben))?",
    re.IGNORECASE,
)
_TABLE_ROW_MONEY_CUE_RE = re.compile(
    r"(?:umsatzsteuer|schuldbetrag|säumniszuschlag|gesamtbetrag|summen|"
    r"mahngebühr|bußgeld|verwarnungsgeld|guthaben|erstattung|nachzahlung|\d{1,2}\.\d{1,2}\.\d{2,4})",
    re.IGNORECASE,
)


class MoneyFact(BaseModel):
    """Parsed monetary amount with normalized float, formatted string, role & direction."""

    amount_eur: float
    formatted_eur: str
    currency: str = "EUR"
    role: MoneyRole
    direction: MoneyDirection = "pay"
    line_id: str | None = None
    confidence: float = 1.0
    from_split_columns: bool = False


class MoneyAuditResult(BaseModel):
    """All extracted money facts alongside reconciliation and AO §240 audit results."""

    items: list[FieldValue] = Field(default_factory=list)
    tax_amount: float | None = None
    late_fee: float | None = None
    total_amount: float | None = None
    refund_amount: float | None = None
    net_direction: MoneyDirection = "pay"
    totals_reconciled: bool | None = None
    late_fee_check_passed: bool | None = None
    notices: list[str] = Field(default_factory=list)


def _format_money(val: float, currency: str = "EUR") -> str:
    return f"{val:.2f}".replace(".", ",") + f" {currency}"


def _parse_de_decimal(raw_num: str, trailing_minus: str = "") -> float:
    cleaned = raw_num.strip()
    last_comma = cleaned.rfind(",")
    last_dot = cleaned.rfind(".")
    if last_dot > last_comma and len(cleaned) - last_dot - 1 == 2:
        # English format (e.g. 1,234.56 or 45.00)
        val = float(cleaned.replace(",", ""))
    else:
        # German format (e.g. 1.234,56 or 250,50)
        val = float(cleaned.replace(".", "").replace(",", "."))
    if trailing_minus == "-" and val > 0:
        val = -val
    return abs(val) if val == 0 else val


def _infer_role_and_direction(
    text: str, pos_index: int = 0, soll_haben: str = "", raw_signed: float = 1.0
) -> tuple[MoneyRole, MoneyDirection]:
    low = text.lower()
    sh = soll_haben.lower().strip()
    receive_cues = ("erstattung", "guthaben", "rückzahlung", "überzahlung", "auszahlung")
    is_receive = any(k in low for k in receive_cues) or sh == "haben" or raw_signed < 0
    if is_receive:
        return "refund_credit", "receive"
    if any(
        k in low
        for k in (
            "gesamtbetrag",
            "rechnungsbetrag",
            "endbetrag",
            "total claim",
            "outstanding amount",
            "amount you owe",
            "total due",
            "balance due",
            "amount payable",
            "remaining balance",
        )
    ):
        return "Gesamtbetrag", "pay"
    if "umsatzsteuer" in low or "summen" in low:
        return ("Säumniszuschlag" if pos_index >= 1 else "Schuldbetrag"), "pay"
    if "säumniszuschlag" in low:
        return "Säumniszuschlag", "pay"
    if "schuldbetrag" in low:
        return "Schuldbetrag", "pay"
    if "mahngebühr" in low:
        return "Mahngebühr", "pay"
    if "verwarnungsgeld" in low:
        return "Verwarnungsgeld", "pay"
    if "bußgeld" in low or "geldbuße" in low:
        return "Bußgeld", "pay"
    if "gebühr" in low or "auslagen" in low:
        return "Gebühren_Auslagen", "pay"
    if "nachzahlung" in low:
        return "back_payment", "pay"
    if "vorauszahlung" in low or "abschlag" in low:
        return "advance", "pay"
    if any(k in low for k in ("monatlich", "miete", "rate", "beitrag")):
        return "monthly_rate", "pay"
    if "kaution" in low:
        return "deposit", "pay"
    if "zur information" in low or "unverbindlich" in low:
        return "other", "info"
    return "other", "pay"


def extract_money_and_audit(lines: list[OcrLine]) -> MoneyAuditResult:
    """Parse explicit EUR values and split EUR|Ct rows, reconciling totals & AO §240 fee."""
    audit = MoneyAuditResult()
    joined_low = "\n".join(line.text.lower() for line in lines)
    has_split_table = ("eur" in joined_low and "ct" in joined_low) or any(
        k in joined_low for k in ("schuldbetrag", "säumniszuschlag", "gesamtbetrag", "summen")
    )

    seen_role_val: set[tuple[str, float, str]] = set()

    for idx_line, line in enumerate(lines):
        prev_txt = lines[idx_line - 1].text if idx_line > 0 else ""
        explicit_hits = list(_EXPLICIT_MONEY_RE.finditer(line.text))
        for idx, em in enumerate(explicit_hits):
            curr_tok = (em.group(1) or em.group(6) or "EUR").strip()
            currency = "EUR" if curr_tok.lower() in ("eur", "€", "euro") else curr_tok.upper()
            raw_num = em.group(2) or em.group(4) or "0,00"
            t_minus = em.group(3) or em.group(5) or ""
            sh_tok = em.group(7) or ""
            signed_val = _parse_de_decimal(raw_num, t_minus)
            val = abs(signed_val)
            ctx_txt = f"{prev_txt} {line.text}".strip()
            line_specific = any(
                w in line.text.lower()
                for w in (
                    "umsatzsteuer",
                    "gesamtbetrag",
                    "summen",
                    "schuldbetrag",
                    "säumniszuschlag",
                )
            )
            role, direction = _infer_role_and_direction(
                line.text if line_specific else ctx_txt,
                pos_index=idx,
                soll_haben=sh_tok,
                raw_signed=signed_val,
            )
            key = (role, val, currency)
            if key not in seen_role_val:
                seen_role_val.add(key)
                audit.items.append(
                    FieldValue(
                        value=MoneyFact(
                            amount_eur=val,
                            formatted_eur=_format_money(val, currency),
                            currency=currency,
                            role=role,
                            direction=direction,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            from_split_columns=False,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        sensitivity="financial",
                        validators_passed=["german_currency_format"],
                    )
                )

        if has_split_table and _TABLE_ROW_MONEY_CUE_RE.search(line.text):
            cleaned = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", " ", line.text)
            cleaned = re.sub(r"\b\d+\.Vj\.\d{2}\b", " ", cleaned)
            cleaned = re.sub(r"\b\d+[.,]\d{2}\b", " ", cleaned)
            cleaned = cleaned.replace("|", " ")
            pairs = list(re.finditer(r"(?<![.\d])(\d{1,6})\s+(\d{2})(?![.\d])", cleaned))
            for idx, pm in enumerate(pairs):
                val = round(int(pm.group(1)) + int(pm.group(2)) / 100.0, 2)
                role, direction = _infer_role_and_direction(line.text, pos_index=idx)
                key = (role, val, "EUR")
                if key not in seen_role_val:
                    seen_role_val.add(key)
                    audit.items.append(
                        FieldValue(
                            value=MoneyFact(
                                amount_eur=val,
                                formatted_eur=_format_money(val, "EUR"),
                                currency="EUR",
                                role=role,
                                direction=direction,
                                line_id=line.line_id,
                                confidence=line.confidence,
                                from_split_columns=True,
                            ).model_dump(),
                            line_id=line.line_id,
                            confidence=line.confidence,
                            status=status_from_confidence(line.confidence),
                            sensitivity="financial",
                            validators_passed=["split_eur_ct_merge"],
                        )
                    )

    # Populate primary role totals (keep refund strictly separated from payment total!)
    has_pay = False
    has_receive = False
    for fv in audit.items:
        data = fv.value
        if not isinstance(data, dict):
            continue
        amt = float(data["amount_eur"])
        role_name = str(data["role"])
        dir_val = str(data.get("direction", "pay"))
        if dir_val == "receive" or role_name == "refund_credit":
            has_receive = True
            if audit.refund_amount is None or amt > audit.refund_amount:
                audit.refund_amount = amt
            continue
        has_pay = True
        if role_name == "Schuldbetrag" and audit.tax_amount is None:
            audit.tax_amount = amt
        elif role_name == "Säumniszuschlag" and audit.late_fee is None:
            audit.late_fee = amt
        elif role_name == "Gesamtbetrag" and audit.total_amount is None:
            audit.total_amount = amt
    if has_receive and not has_pay:
        audit.net_direction = "receive"
        audit.notices.append("Refund/credit (Erstattung/Guthaben) detected; no payment requested.")
    elif has_pay:
        audit.net_direction = "pay"

    if (
        audit.tax_amount is not None
        and audit.late_fee is not None
        and audit.total_amount is not None
    ):
        expected_total = round(audit.tax_amount + audit.late_fee, 2)
        audit.totals_reconciled = abs(expected_total - audit.total_amount) < 0.01
        if not audit.totals_reconciled:
            audit.notices.append(
                f"Amount mismatch: tax ({audit.tax_amount:.2f}) + fee ({audit.late_fee:.2f}) "
                f"!= total ({audit.total_amount:.2f})."
            )

    if audit.tax_amount is not None and audit.late_fee is not None and "240" in joined_low:
        rounded_base = math.floor(audit.tax_amount / 50.0) * 50.0
        expected_1pct = round(rounded_base * 0.01, 2)
        # AO §240 charges 1% per started month of arrears
        if expected_1pct > 0:
            ratio = audit.late_fee / expected_1pct
            audit.late_fee_check_passed = abs(ratio - round(ratio)) < 0.01 and round(ratio) >= 1
            if not audit.late_fee_check_passed:
                audit.notices.append(
                    f"AO §240 late fee check notice: fee {audit.late_fee:.2f} EUR is not an "
                    f"exact multiple of 1% on {rounded_base:.0f} EUR ({expected_1pct:.2f} EUR/mo)."
                )

    return audit
