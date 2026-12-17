"""Pydantic v2 domain models and JSON Schema generation for cipm-cli."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from cipm_cli import PARSER_VERSION, REGULATORY_NOTICE

DecisionType = Literal["accepted", "denied"]
CategoryType = Literal[
    "new_medicine",
    "new_indication",
    "offer_alteration",
    "allegations",
    "unknown",
]


class SessionLink(BaseModel):
    """Discovered CIPM session PDF entry from the Ministry of Health portal."""

    session_number: int
    title: str
    url: str
    is_extraordinary: bool = False
    is_broken_link: bool = False
    warning: str | None = None


class Presentation(BaseModel):
    """Single pharmaceutical presentation row extracted from a CIPM agreement table."""

    cn: str = Field(..., pattern=r"^\d{6}$", description="6-digit Spanish Código Nacional")
    laboratory: str | None = None
    medicine_name: str
    format_desc: str | None = None
    pvl: float | None = Field(
        default=None,
        description="PVL (Precio de Venta de Laboratorio) in EUR; None for denied/exclusion",
    )
    pvl_previous: float | None = Field(
        default=None,
        description="Previous PVL in EUR for price revision (offer_alteration) agreements",
    )
    criteria_raw: str | None = None
    criteria_codes: list[str] = Field(default_factory=list)
    source_page: int | None = None


class Expediente(BaseModel):
    """Single medicine dossier (expediente) evaluated in a CIPM session."""

    session_number: int
    session_date: str | None = None
    expediente_index: int
    medicine_heading: str
    decision: DecisionType
    category: CategoryType
    subcategory: str | None = Field(
        default=None, description="Optional Era 1 subcategory such as A.1 or A.2"
    )
    active_ingredient: str | None = None
    atc_code: str | None = Field(default=None, description="Canonical 7-char WHO ATC code")
    atc_raw: str | None = Field(
        default=None, description="Raw ATC string if non-canonical or malformed in source PDF"
    )
    atc_level1: str | None = None
    atc_level2: str | None = None
    atc_level3: str | None = None
    atc_level4: str | None = None
    atc_level5: str | None = None
    authorized_indication: str | None = None
    financed_indication: str | None = None
    target_indication: str | None = None
    prescription_conditions: str | None = None
    has_visado: bool | None = None
    is_hospital_use: bool | None = None
    is_hospital_dispensing: bool | None = None
    has_seguimed: bool | None = None
    resolution_text: str | None = None
    criteria_codes: list[str] = Field(default_factory=list)
    presentations: list[Presentation] = Field(default_factory=list)
    # Scientific traceability & audit metadata
    source_url: str
    pdf_sha256: str
    source_page: int
    parser_version: str = PARSER_VERSION
    extracted_at: str


class ParsingAudit(BaseModel):
    """Internal cross-validation audit comparing PDF TOC items against parsed expedientes."""

    session_number: int
    template_era: Literal["era1", "era2"]
    toc_detected: bool
    toc_items_count: int
    extracted_expedientes_count: int
    extraction_rate: float | None = Field(
        default=None,
        description="extracted / toc_items_count when TOC is present, else None",
    )
    toc_items: list[str] = Field(default_factory=list)
    missing_from_body: list[str] = Field(default_factory=list)
    extra_in_body: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    pdf_sha256: str
    source_url: str
    parser_version: str = PARSER_VERSION
    extracted_at: str


class SessionRecord(BaseModel):
    """Normalized CIPM session metadata."""

    session_number: int
    session_date: str | None = None
    session_date_raw: str | None = None
    title: str | None = None
    source_url: str
    pdf_sha256: str
    pdf_pages: int
    template_era: Literal["era1", "era2"]
    parser_version: str = PARSER_VERSION
    extracted_at: str
    accepted_count: int = 0
    denied_count: int = 0
    expedientes_count: int = 0
    presentations_count: int = 0
    toc_items_count: int = 0
    extraction_rate: float | None = None


class ParsedSession(BaseModel):
    """Complete result of parsing a single CIPM PDF."""

    session: SessionRecord
    expedientes: list[Expediente]
    audit: ParsingAudit


class CimaInfo(BaseModel):
    """Normalized subset of AEMPS CIMA REST API metadata for a 6-digit CN."""

    cn: str
    found: bool
    nregistro: str | None = None
    nombre: str | None = None
    pactivos: str | None = None
    labtitular: str | None = None
    labcomercializador: str | None = None
    cpresc: str | None = None
    comerc: bool | None = None
    receta: bool | None = None
    generico: bool | None = None
    biosimilar: bool | None = None
    huerfano: bool | None = None
    triangulo: bool | None = None
    psum: bool | None = None
    ema: bool | None = None
    forma_farmaceutica: str | None = None
    atcs: list[dict[str, Any]] = Field(default_factory=list)
    ficha_tecnica_url: str | None = None
    prospecto_url: str | None = None
    fetched_at: str | None = None


class ErrorPayload(BaseModel):
    """Structured JSON error written to stderr."""

    error: str
    code: str
    retries: list[str] = Field(default_factory=list)


class CommandEnvelope(BaseModel):
    """Standard JSON output envelope with mandatory regulatory notice."""

    notice: str = REGULATORY_NOTICE
    data: Any


def get_json_schemas() -> dict[str, Any]:
    """Return JSON Schemas for all public output models (for `cipm schema`)."""
    return {
        "schema_version": PARSER_VERSION,
        "notice": REGULATORY_NOTICE,
        "models": {
            "SessionRecord": SessionRecord.model_json_schema(),
            "Expediente": Expediente.model_json_schema(),
            "Presentation": Presentation.model_json_schema(),
            "ParsingAudit": ParsingAudit.model_json_schema(),
            "CimaInfo": CimaInfo.model_json_schema(),
            "ErrorPayload": ErrorPayload.model_json_schema(),
        },
    }
