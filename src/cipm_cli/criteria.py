"""Official legal criteria definitions from RDL 1/2015 and WHO ATC Level 1 groups."""

from __future__ import annotations

from typing import TypedDict


class LegalCriterion(TypedDict):
    code: str
    article: str
    short_label: str
    description: str
    legal_source: str


LEGAL_SOURCE = (
    "Real Decreto Legislativo 1/2015, de 24 de julio, por el que se aprueba el texto "
    "refundido de la Ley de garantías y uso racional de los medicamentos y productos sanitarios."
)

CRITERIA_DEFINITIONS: dict[str, LegalCriterion] = {
    "a": {
        "code": "a",
        "article": "Art. 92.1.a)",
        "short_label": "Gravedad, duración y secuelas de las patologías",
        "description": (
            "Gravedad, duración y secuelas de las distintas patologías para las que resulten indicados."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "b": {
        "code": "b",
        "article": "Art. 92.1.b)",
        "short_label": "Necesidades específicas de ciertos colectivos",
        "description": "Necesidades específicas de ciertos colectivos.",
        "legal_source": LEGAL_SOURCE,
    },
    "c": {
        "code": "c",
        "article": "Art. 92.1.c)",
        "short_label": "Valor terapéutico y social e incremento coste-efectividad",
        "description": (
            "Valor terapéutico y social del medicamento y beneficio clínico incremental del mismo "
            "teniendo en cuenta su relación coste-efectividad."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "d": {
        "code": "d",
        "article": "Art. 92.1.d)",
        "short_label": "Racionalización del gasto e impacto presupuestario",
        "description": (
            "Racionalización del gasto público destinado a prestación farmacéutica e impacto "
            "presupuestario en el Sistema Nacional de Salud."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "e": {
        "code": "e",
        "article": "Art. 92.1.e)",
        "short_label": "Existencia de medicamentos u otras alternativas",
        "description": (
            "Existencia de medicamentos u otras alternativas terapéuticas para las mismas "
            "afecciones a menor precio o inferior coste de tratamiento."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "f": {
        "code": "f",
        "article": "Art. 92.1.f)",
        "short_label": "Grado de innovación del medicamento",
        "description": "Grado de innovación del medicamento.",
        "legal_source": LEGAL_SOURCE,
    },
    "Art. 92.2": {
        "code": "Art. 92.2",
        "article": "Art. 92.2",
        "short_label": "Utilidad terapéutica y necesidad de protección de la salud pública",
        "description": (
            "Criterios de utilidad terapéutica, necesidad de protección de la salud pública "
            "y circunstancias excepcionales para la inclusión o exclusión de la prestación farmacéutica."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "Art. 93": {
        "code": "Art. 93",
        "article": "Art. 93",
        "short_label": "Exclusión de medicamentos de la prestación farmacéutica",
        "description": (
            "Criterios para la exclusión total o parcial de medicamentos de la financiación "
            "con fondos públicos del Sistema Nacional de Salud."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "Art. 96": {
        "code": "Art. 96",
        "article": "Art. 96",
        "short_label": "Revisión de precios de medicamentos financiados",
        "description": (
            "Revisión de precios de medicamentos financiados (incluyendo Art. 96.2 por cambios "
            "en circunstancias económicas, técnicas, sanitarias o valoración de la utilidad terapéutica)."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "Art. 96.2": {
        "code": "Art. 96.2",
        "article": "Art. 96.2",
        "short_label": "Revisión de precios por circunstancias económicas, técnicas o sanitarias",
        "description": (
            "Revisión de los precios fijados cuando lo exijan cambios en las circunstancias "
            "económicas, técnicas, sanitarias o en la valoración de la utilidad terapéutica."
        ),
        "legal_source": LEGAL_SOURCE,
    },
    "Art. 98": {
        "code": "Art. 98",
        "article": "Art. 98",
        "short_label": "Sistema de precios de referencia y agrupaciones homogéneas",
        "description": (
            "Sistema de precios de referencia y revisión asociada a conjuntos y agrupaciones "
            "homogéneas de medicamentos."
        ),
        "legal_source": LEGAL_SOURCE,
    },
}

ATC_LEVEL1_GROUPS: dict[str, str] = {
    "A": "Tracto alimentario y metabolismo",
    "B": "Sangre y órganos hematopoyéticos",
    "C": "Sistema cardiovascular",
    "D": "Dermatológicos",
    "G": "Sistema genitourinario y hormonas sexuales",
    "H": "Preparados hormonales sistémicos (excl. hormonas sexuales e insulinas)",
    "J": "Antiinfecciosos para uso sistémico",
    "L": "Agentes antineoplásicos e inmunomoduladores",
    "M": "Sistema musculoesquelético",
    "N": "Sistema nervioso",
    "P": "Productos antiparasitarios, insecticidas y repelentes",
    "R": "Sistema respiratorio",
    "S": "Órganos de los sentidos",
    "V": "Varios",
}


def lookup_criterion(query: str) -> LegalCriterion | None:
    """Resolve a criterion letter or article (case-insensitive, stripping parentheses)."""
    cleaned = query.strip().rstrip(")").strip()
    if not cleaned:
        return None
    if cleaned.lower() in CRITERIA_DEFINITIONS:
        return CRITERIA_DEFINITIONS[cleaned.lower()]
    for key, val in CRITERIA_DEFINITIONS.items():
        if key.lower() == cleaned.lower():
            return val
    # Allow matching "96.2" -> "Art. 96.2"
    prefixed = f"Art. {cleaned}"
    for key, val in CRITERIA_DEFINITIONS.items():
        if key.lower() == prefixed.lower():
            return val
    return None
