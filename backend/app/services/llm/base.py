"""Unified LLMProvider protocol and reversible PII tokenizer for external cloud calls."""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.services.llm.runtime import LLMUsage

# PII entity detection patterns for strict outbound cloud tokenization
_IBAN_RE = re.compile(
    r"\b([A-Z]{2})[\s_]*(\d{2})(?:[\s_]*([A-Z0-9]{4})){2,6}[\s_]*([A-Z0-9]{1,4})\b"
)
_BIC_LABELED_RE = re.compile(r"(?i)\b(BIC\s*[:#]?\s*)([A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s\-/]*|\(\s*0\d{2,5}\s*\)[\s\-/]*|0\d{2,5}[\s\-/]+)"
    r"\d{2,6}(?:[\s\-/]*\d{2,6}){1,3}(?!\d)"
)
_STEUER_RE = re.compile(r"\b(\d{2,5}/\d{3,6}|\d{2}\s?\d{3}\s?\d{3}\s?\d{3})\b")
_PIN_RE = re.compile(
    r"(?i)\b((?:PIN|TAN|Passwort|Password|Kennwort)\s*[:#]?\s*)([A-Za-z0-9!@#$%^*_\-]{4,24})\b"
)
_LOGIN_RE = re.compile(
    r"(?i)\b((?:Login|Benutzername|Username|Zugangscode|User-?ID)\s*[:#]?\s*)"
    r"([A-Za-z0-9.\-_/]{3,40})\b"
)
_CASE_REF_RE = re.compile(r"\b\d{2,4}\.\d{2}\.\d{5,8}\.\d\b")
_LABELED_REF_RE = re.compile(
    r"(?i)\b((?:Aktenzeichen|Gesch[äa]ftszeichen|Az\.?|Kundennummer|Vertragsnummer|"
    r"Versicherungsnummer|Rechnungsnummer|Kassenzeichen|Mandatsreferenz|"
    r"Mitgliedsnummer|Rentenversicherungsnummer|BG-?Nummer|AZR-?Nummer|"
    r"Steuernummer|Steuer-?ID|Gl[äa]ubiger-?ID|Verwendungszweck|"
    r"Case\s*(?:No\.?|Number|Ref\.?|Reference)|Customer\s*(?:No\.?|Number|ID)|"
    r"Reference(?:\s*No\.?)?|File\s*(?:No\.?|Ref\.?)|Account\s*(?:No\.?|Number))"
    r"\s*(?:bei\s+Zahlung)?\s*[:#]?\s*)([A-Z0-9][A-Z0-9.\-/\s]{3,34}?)(?=\s*(?:[,;\n]|$|\||\]))"
)
_PLATE_RE = re.compile(r"(?<!\S)([A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4})(?!\S)")
_DOB_RE = re.compile(
    r"(?i)\b((?:Geboren\s+am|Geburtsdatum|geb\.|born(?:\s+on)?|date\s+of\s+birth)\s*[:#]?\s*)"
    r"(\d{1,2}\.\d{1,2}\.\d{2,4}(?:\s+(?:in\s+)?[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-/]{2,32})?)"
)
_STREET_ADDR_RE = re.compile(
    r"\b([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]{2,32}(?:straße|strasse|str\.|weg|pfad|platz|allee|gasse|ring|"
    r"damm|ufer)\s+\d{1,4}[a-zA-Z]?)\b",
    re.IGNORECASE,
)
_POSTCODE_CITY_RE = re.compile(r"\b(\d{5}\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]{2,28})\b")
_SALUTATION_NAME_RE = re.compile(
    r"\b((?:Herrn?|Frau|Mr\.?|Mrs\.?|Ms\.?|Dr\.?|Prof\.)\s+)"
    r"([A-ZÄÖÜ][a-zäöüß\-]{1,24}(?:\s+[A-ZÄÖÜ][a-zäöüß\-]{1,24}){0,3})"
)
_TYPED_TOKEN_RE = re.compile(
    r"\[(?:PERSON|ADDR|IBAN|BIC|PHONE|EMAIL|REF|TAXID|PLATE|LOGIN|PIN|DOB|PII)_\d+\]"
)


@dataclass(frozen=True)
class LLMCompletion:
    """Normalized response from local Ollama, mock, or cloud LLM backend."""

    content: str
    model_used: str
    provider_used: str
    usage: LLMUsage = field(default_factory=LLMUsage)


class LLMProvider(Protocol):
    """Unified provider contract: `generate(messages, schema=None, images=None, **opts)`."""

    provider_name: str

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        """Generate completion (structured JSON when schema is supplied, optional vision crops)."""
        ...

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMCompletion:
        """Convenience wrapper mapping system+user prompts into `generate(...)`."""
        ...


async def call_llm_provider(
    provider: LLMProvider,
    *,
    messages: list[dict[str, Any]],
    schema: dict[str, Any] | None = None,
    images: list[bytes | str] | None = None,
    **opts: Any,
) -> LLMCompletion:
    """Invoke `provider.generate(...)`, falling back to `.complete(...)` for mocks."""
    if hasattr(provider, "generate"):
        try:
            sig = inspect.signature(provider.generate)
            has_varkw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
            filtered_opts = (
                opts
                if has_varkw
                else {k: v for k, v in opts.items() if k in sig.parameters}
            )
            supports_images = has_varkw or ("images" in sig.parameters)
        except (TypeError, ValueError):
            filtered_opts = opts
            supports_images = images is not None

        if images is not None and supports_images:
            return await provider.generate(messages, schema=schema, images=images, **filtered_opts)
        return await provider.generate(messages, schema=schema, **filtered_opts)
    sys_msg = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
    usr_msg = "\n\n".join(str(m.get("content", "")) for m in messages if m.get("role") != "system")
    return await provider.complete(
        system_prompt=sys_msg,
        user_prompt=usr_msg,
        json_mode=bool(schema is not None or opts.get("json_mode")),
    )


class ReversiblePiiMasker:
    """Deterministic reversible tokenizer substituting personal PII with `[KIND_N]` tokens."""

    def __init__(
        self,
        extra_secrets: list[str] | None = None,
        *,
        person_names: list[str] | None = None,
        addresses: list[str] | None = None,
        references: list[str] | None = None,
        plates: list[str] | None = None,
        phones: list[str] | None = None,
        logins: list[str] | None = None,
    ) -> None:
        self._forward: dict[str, str] = {}
        self._reverse: dict[str, str] = {}
        self._counters: dict[str, int] = {}
        self._extra_typed: list[tuple[str, str]] = []

        for val in person_names or []:
            self._register_literal("PERSON", val)
        for val in addresses or []:
            self._register_literal("ADDR", val)
        for val in references or []:
            self._register_literal("REF", val)
        for val in plates or []:
            self._register_literal("PLATE", val)
        for val in phones or []:
            self._register_literal("PHONE", val)
        for val in logins or []:
            self._register_literal("LOGIN", val)
        for val in extra_secrets or []:
            self._register_literal("PII", val)

    def _register_literal(self, kind: str, raw: str) -> None:
        clean = raw.strip()
        if len(clean) >= 3 and not clean.isdigit() or len(clean) >= 4:
            self._extra_typed.append((kind, clean))

    def _token_for(self, kind: str, original: str) -> str:
        norm = original.strip()
        if not norm:
            return original
        if norm in self._forward:
            return self._forward[norm]
        idx = self._counters.get(kind, 0) + 1
        self._counters[kind] = idx
        tok = f"[{kind}_{idx}]"
        self._forward[norm] = tok
        self._reverse[tok] = norm
        return tok

    @property
    def token_map(self) -> dict[str, str]:
        """Return copy of `{TOKEN: masked_category}` metadata (never raw secrets in UI)."""
        return {tok: tok.strip("[]").split("_", 1)[0] for tok in self._reverse}

    def mask(self, text: str) -> str:
        """Replace PII entities deterministically while leaving orgs/statutes/amounts intact."""
        if not text:
            return text
        out = text

        # 1. Explicit caller-supplied literals (persons, addresses, plates, logins, refs, etc.)
        for kind, lit in sorted(self._extra_typed, key=lambda kv: len(kv[1]), reverse=True):
            if lit in out:
                tok = self._token_for(kind, lit)
                out = out.replace(lit, tok)

        # 2. Structured PII patterns (most specific first)
        out = _IBAN_RE.sub(
            lambda m: (
                m.group(0)
                if len(re.sub(r"[\s_]+", "", m.group(0))) < 15
                or re.match(r"^DE\d{2}(?:ZZZ|FA)", re.sub(r"[\s_]+", "", m.group(0)).upper())
                else self._token_for("IBAN", m.group(0))
            ),
            out,
        )
        out = _BIC_LABELED_RE.sub(
            lambda m: f"{m.group(1)}{self._token_for('BIC', m.group(2))}", out
        )
        out = _EMAIL_RE.sub(lambda m: self._token_for("EMAIL", m.group(0)), out)
        out = _PIN_RE.sub(lambda m: f"{m.group(1)}{self._token_for('PIN', m.group(2))}", out)
        out = _LOGIN_RE.sub(lambda m: f"{m.group(1)}{self._token_for('LOGIN', m.group(2))}", out)
        out = _DOB_RE.sub(lambda m: f"{m.group(1)}{self._token_for('DOB', m.group(2))}", out)
        out = _CASE_REF_RE.sub(lambda m: self._token_for("REF", m.group(0)), out)
        out = _LABELED_REF_RE.sub(
            lambda m: (
                m.group(0)
                if _TYPED_TOKEN_RE.search(m.group(2))
                else f"{m.group(1)}{self._token_for('REF', m.group(2))}"
            ),
            out,
        )
        out = _STEUER_RE.sub(lambda m: self._token_for("TAXID", m.group(0)), out)
        out = _PHONE_RE.sub(lambda m: self._token_for("PHONE", m.group(0)), out)
        out = _PLATE_RE.sub(
            lambda m: (
                m.group(0)
                if re.match(r"^(?:DE|EUR|BG|NR)\b", m.group(1))
                else self._token_for("PLATE", m.group(1))
            ),
            out,
        )
        out = _STREET_ADDR_RE.sub(lambda m: self._token_for("ADDR", m.group(1)), out)
        out = _POSTCODE_CITY_RE.sub(lambda m: self._token_for("ADDR", m.group(1)), out)
        out = _SALUTATION_NAME_RE.sub(
            lambda m: f"{m.group(1)}{self._token_for('PERSON', m.group(2))}", out
        )
        return out

    def unmask(self, text: str, *, drop_unknown: bool = True) -> str:
        """Restore known PII tokens and drop unknown invented `[KIND_N]` tokens."""
        out = text
        for tok, orig in self._reverse.items():
            out = out.replace(tok, orig)
        if drop_unknown:
            out = _TYPED_TOKEN_RE.sub("", out)
            out = re.sub(r"[ \t]{2,}", " ", out)
        return out

    def round_trip_missing_tokens(self, source_masked: str, response_text: str) -> list[str]:
        """List tokens present in the sent prompt that are missing in the model response."""
        sent_tokens = set(_TYPED_TOKEN_RE.findall(source_masked))
        return sorted(tok for tok in sent_tokens if tok not in response_text)


def scan_outbound_pii_leaks(
    payload_text: str,
    *,
    forbidden_literals: list[str] | None = None,
) -> list[str]:
    """Verify an outbound cloud payload contains zero raw PII patterns or known literals."""
    leaks: list[str] = []
    if not payload_text:
        return leaks

    for lit in forbidden_literals or []:
        clean = lit.strip()
        if len(clean) >= 4 and clean.lower() in payload_text.lower():
            leaks.append("unmasked_known_literal")

    for m in _IBAN_RE.finditer(payload_text):
        compact = re.sub(r"[\s_]+", "", m.group(0)).upper()
        if len(compact) >= 15 and not re.match(r"^DE\d{2}(?:ZZZ|FA)", compact):
            leaks.append("unmasked_iban")
    if _EMAIL_RE.search(payload_text):
        leaks.append("unmasked_email")
    if _PHONE_RE.search(payload_text):
        leaks.append("unmasked_phone")
    if _PIN_RE.search(payload_text):
        leaks.append("unmasked_pin")
    if _LOGIN_RE.search(payload_text):
        leaks.append("unmasked_login")
    if _DOB_RE.search(payload_text):
        leaks.append("unmasked_dob")
    return leaks


def redact_german_pii(text: str) -> str:
    """Stateless redaction helper masking IBAN, email, PIN, login, and tax IDs."""
    redacted = _IBAN_RE.sub("[REDACTED_IBAN]", text)
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
    redacted = _PIN_RE.sub(r"\1[REDACTED_PIN]", redacted)
    redacted = _LOGIN_RE.sub(r"\1[REDACTED_LOGIN]", redacted)
    redacted = _STEUER_RE.sub("[REDACTED_TAX_ID]", redacted)
    return redacted
