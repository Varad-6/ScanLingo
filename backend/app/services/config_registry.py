"""Pydantic-validated loader for the data-driven `/config/` YAML registry."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
_DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"


class MatchTerm(BaseModel):
    """Weighted keyword/phrase cue inside a document type definition."""

    term: str
    w: float = 1.0


class DocTypeMatchRule(BaseModel):
    """Positive and negative matching terms for weighted document classification."""

    any: list[MatchTerm] = Field(default_factory=list)
    none: list[MatchTerm] = Field(default_factory=list)


class DocTypeExtractConfig(BaseModel):
    """Expected amount and deadline families for a document type."""

    amounts: list[str] = Field(default_factory=list)
    deadlines: list[str] = Field(default_factory=list)


class DocTypeConfig(BaseModel):
    """Single YAML document-type descriptor from `/config/doc_types/*.yaml`."""

    id: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    match: DocTypeMatchRule = Field(default_factory=DocTypeMatchRule)
    required_fields: list[str] = Field(default_factory=list)
    extract: DocTypeExtractConfig = Field(default_factory=DocTypeExtractConfig)
    validators: list[str] = Field(default_factory=list)
    risk_triggers: list[str] = Field(default_factory=list)
    action_template: str = "review_informational_or_refund"
    consult_hint: str = "none"
    guidance: str = ""
    llm_focus: str = ""
    llm_addendum: str | None = None


class ActionTemplateConfig(BaseModel):
    """Reusable deterministic fallback action/summary template."""

    id: str
    title: str
    owner_hint: str = "Recipient"
    fallback_summary_tpl: str = ""
    steps: list[str] = Field(default_factory=list)


class RiskTriggerConfig(BaseModel):
    """Severity and English description for statutory/consequence keyword triggers."""

    keywords: list[str] = Field(default_factory=list)
    severity: str = "high"
    label_en: str = ""


class DocumentRequestCue(BaseModel):
    """Canonical requested document cue from `labels_de.yaml`."""

    key: str
    label_en: str


class ConfigRegistry(BaseModel):
    """Unified typed container loaded deterministically from `/config/` YAML files."""

    doc_types: dict[str, DocTypeConfig] = Field(default_factory=dict)
    canonical_labels: dict[str, list[str]] = Field(default_factory=dict)
    requested_document_cues: list[DocumentRequestCue] = Field(default_factory=list)
    phrases: dict[str, Any] = Field(default_factory=dict)
    statutes: dict[str, str] = Field(default_factory=dict)
    authority_categories: dict[str, list[str]] = Field(default_factory=dict)
    risk_triggers: dict[str, RiskTriggerConfig] = Field(default_factory=dict)
    consult_hints: dict[str, str] = Field(default_factory=dict)
    action_templates: dict[str, ActionTemplateConfig] = Field(default_factory=dict)


def _safe_load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


@lru_cache(maxsize=4)
def load_config_registry(config_dir_str: str = "") -> ConfigRegistry:
    """Load every YAML file from `/config/` cleanly with schema validation."""
    base = Path(config_dir_str) if config_dir_str else _DEFAULT_CONFIG_DIR
    if not base.is_dir():
        base = _DEFAULT_CONFIG_DIR

    # 1. labels_de.yaml
    labels_raw = _safe_load_yaml(base / "labels_de.yaml")
    cl_raw = labels_raw.get("canonical_labels", {})
    canonical_labels: dict[str, list[str]] = {}
    req_cues: list[DocumentRequestCue] = []
    if isinstance(cl_raw, dict):
        for k, v in cl_raw.items():
            if k == "requested_documents" and isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and "key" in item and "label_en" in item:
                        req_cues.append(DocumentRequestCue.model_validate(item))
            elif isinstance(v, list):
                canonical_labels[str(k)] = [str(s) for s in v]

    # 2. phrases_de.yaml & statutes.yaml
    phrases_raw = _safe_load_yaml(base / "phrases_de.yaml")
    statutes_raw = _safe_load_yaml(base / "statutes.yaml").get("statutes", {})
    statutes = (
        {str(k): str(v) for k, v in statutes_raw.items()}
        if isinstance(statutes_raw, dict)
        else {}
    )

    # 3. authorities.yaml
    auth_raw = _safe_load_yaml(base / "authorities.yaml").get("authority_categories", {})
    auth_cats: dict[str, list[str]] = {}
    if isinstance(auth_raw, dict):
        for cat, body in auth_raw.items():
            if isinstance(body, dict) and isinstance(body.get("patterns"), list):
                auth_cats[str(cat)] = [str(p) for p in body["patterns"]]

    # 4. risk_rules.yaml
    risk_raw = _safe_load_yaml(base / "risk_rules.yaml")
    rt_raw = risk_raw.get("risk_triggers", {})
    risk_triggers: dict[str, RiskTriggerConfig] = {}
    if isinstance(rt_raw, dict):
        for k, v in rt_raw.items():
            if isinstance(v, dict):
                risk_triggers[str(k)] = RiskTriggerConfig.model_validate(v)
    ch_raw = risk_raw.get("consult_hints", {})
    consult_hints = (
        {str(k): str(v) for k, v in ch_raw.items()} if isinstance(ch_raw, dict) else {}
    )

    # 5. action_templates/*.yaml
    action_templates: dict[str, ActionTemplateConfig] = {}
    at_dir = base / "action_templates"
    if at_dir.is_dir():
        for fp in sorted(at_dir.glob("*.yaml")):
            data = _safe_load_yaml(fp)
            if data:
                at = ActionTemplateConfig.model_validate(data)
                action_templates[at.id] = at

    # 6. doc_types/*.yaml
    doc_types: dict[str, DocTypeConfig] = {}
    dt_dir = base / "doc_types"
    if dt_dir.is_dir():
        for fp in sorted(dt_dir.glob("*.yaml")):
            data = _safe_load_yaml(fp)
            if data:
                dt = DocTypeConfig.model_validate(data)
                doc_types[dt.id] = dt

    return ConfigRegistry(
        doc_types=doc_types,
        canonical_labels=canonical_labels,
        requested_document_cues=req_cues,
        phrases=phrases_raw,
        statutes=statutes,
        authority_categories=auth_cats,
        risk_triggers=risk_triggers,
        consult_hints=consult_hints,
        action_templates=action_templates,
    )
