"""PyMuPDF-based PDF parser for Spanish CIPM agreement documents (Era 1 & Era 2)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import pymupdf

from cipm_cli import PARSER_VERSION
from cipm_cli.models import (
    CategoryType,
    DecisionType,
    Expediente,
    ParsedSession,
    ParsingAudit,
    Presentation,
    SessionRecord,
)

# ---------------------------------------------------------------------------
# Constants & Regexes
# ---------------------------------------------------------------------------

SPANISH_MONTHS: dict[str, int] = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

SESSION_META_RE = re.compile(
    r"(?i)Sesi[oó]n\s+(?:extraordinaria\s+)?(\d+)\s+de\s+(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})"
)

REUNIDA_DATE_RE = re.compile(
    r"(?i)reunida\s+el\s+(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})"
)

FILENAME_SESSION_RE = re.compile(r"(?i)CIPM[_\-\s]+(?:EXTRAORDINARIA[_\-\s]+)?(\d{3})\b")

CN_RE = re.compile(r"^\d{6}$")
ATC_CANONICAL_RE = re.compile(r"\b([A-Z]\d{2}[A-Z]{2}\d{2})\b")
ATC_MALFORMED_RE = re.compile(
    r"\b([A-Z]\d{2}[A-Z]{1,2}\d{1,3}|[A-Z]\d{3}[A-Z]{2}\d{2}|[A-Z]\d{2}[A-Z]\s+[A-Z])\b"
)

# Running header patterns to strip
HEADER_NOISE_PATTERNS = (
    "SECRETARIA DE ESTADO DE SANIDAD",
    "SECRETARIA DE ESTADO DE",
    "SECRETARIA DE ESTADO",
    "SECRETARIA GENERAL DE SANIDAD",
    "SECRETARIA GENERAL DE SANIDAD Y CONSUMO",
    "MINISTERIO DE SANIDAD",
    "MINISTERIO",
    "DE SANIDAD",
    "SANIDAD",
)

# TOC line: ends with leader dots + page number
TOC_ENTRY_RE = re.compile(r"^(.*?)\.{2,}\s*(\d+)\s*$")

# Decision headings (Era 1 and Era 2)
DECISION_ACCEPTED_RE = re.compile(
    r"(?i)^1[\)\.]\s*Acuerdos\s+de\s+Precio\s+y\s+Financiaci[oó]n"
)
DECISION_DENIED_RE = re.compile(
    r"(?i)^2[\)\.]\s*Acuerdos\s+denegatorios"
)

# Category headings — MUST be checked BEFORE Roman numerals (c) and d) trap!)
ERA2_CATEGORY_RE = re.compile(
    r"(?i)^([a-d])\)\s*(Nuevos?\s+Medicamentos?|Nuevas?\s+Indicaci[oó]n(?:es)?|Alteraciones?\s+(?:en|de)\s+la\s+Oferta|Alegaciones)\.?\s*$"
)
ERA1_CATEGORY_FULL_RE = re.compile(
    r"(?i)^([A-D])[\)\.]\s*(NUEVOS?\s+MEDICAMENTOS?|NUEVAS?\s+INDICACIONES?|ALTERACIONES?\s+(?:EN|DE)\s+LA\s+OFERTA|ALEGACIONES)\.?\s*\)?\s*$"
)
ERA1_CATEGORY_LETTER_ONLY_RE = re.compile(r"^([A-D])[\)\.]\s*$")
ERA1_CATEGORY_LABEL_ONLY_RE = re.compile(
    r"(?i)^(NUEVOS?\s+MEDICAMENTOS?|NUEVAS?\s+INDICACIONES?|ALTERACIONES?\s+(?:EN|DE)\s+LA\s+OFERTA|ALEGACIONES)\.?\s*$"
)
ERA1_SUBCATEGORY_RE = re.compile(r"^(A\.[12])\b(.*)$")

# Era 2 Roman numeral medicine heading: 1..49 only (no c/d/m to avoid category collision)
ERA2_MEDICINE_RE = re.compile(
    r"^(?:xl|x{0,3})(?:ix|iv|v?i{0,3})\)\s*(.+)$", re.IGNORECASE
)
ROMAN_VALID_RE = re.compile(
    r"^(?:xl(?:ix|iv|v?i{0,3})|x{1,3}(?:ix|iv|v?i{0,3})|ix|iv|vi{0,3}|i{1,3})\)",
    re.IGNORECASE,
)

# Era 1 bullet medicine heading: "o NAME" where NAME is mostly uppercase
ERA1_BULLET_INLINE_RE = re.compile(r"^o\s+(.+)$")

# Table header markers
TABLE_HEADER_MARKERS = (
    "LABORATORIO",
    "MEDICAMENTO",
    "CRITERIOS PARA",
    "PRECIO ACTUAL",
    "PRECIO NUEVO",
    "PRECIO €",
)

# Criteria regexes
CRITERIA_ARTICLE_RE = re.compile(
    r"(?i)\b(?:art(?:[ií]culos?|s)?\.?\s*)(92\.2|96\.2|93|96|98)\b"
)
CRITERIA_LETTER_PAREN_RE = re.compile(r"(?i)(?<![a-záéíóúñ])([a-f])\s*\)")
CRITERIA_STANDALONE_LETTERS_RE = re.compile(
    r"(?i)(?:^|[\s,;y])([a-f])(?=$|[\s,;\.\)])"
)

# Metadata section labels inside an expediente
LABEL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("principio_activo", re.compile(r"(?i)^Principios?\s+activos?\s*:\s*(.*)$")),
    (
        "auth_and_fin_indication",
        re.compile(
            r"(?i)^Indicaci[oó]n(?:es)?\s+terap[eé]utica(?:s)?\s+autorizada(?:s)?\s+y\s+financiada(?:s)?\s*:\s*(.*)$"
        ),
    ),
    (
        "authorized_indication",
        re.compile(
            r"(?i)^Indicaci[oó]n(?:es)?\s+terap[eé]utica(?:s)?\s+autorizada(?:s)?\s*:\s*(.*)$"
        ),
    ),
    (
        "financed_indication",
        re.compile(
            r"(?i)^Indicaci[oó]n(?:es)?\s+terap[eé]utica(?:s)?\s+financiada(?:s)?\s*:\s*(.*)$"
        ),
    ),
    (
        "target_indication",
        re.compile(
            r"(?i)^Indicaci[oó]n(?:es)?\s+terap[eé]utica(?:s)?\s+objeto(?:s)?\s+de\s+est[eo]s?\s+expedientes?\s*:\s*(.*)$"
        ),
    ),
    (
        "generic_indication",
        re.compile(r"(?i)^Indicaci[oó]n(?:es)?\s+terap[eé]utica(?:s)?\s*:\s*(.*)$"),
    ),
    (
        "prescription_conditions",
        re.compile(
            r"(?i)^Condiciones\s+de\s+prescripci[oó]n\s+y\s+dispensaci[oó]n\s*:\s*(.*)$"
        ),
    ),
    (
        "resolution",
        re.compile(
            r"(?i)^(Con\s+respecto\s+a\s+est[eo]s?\s+medicamentos?.*|La\s+Comisi[oó]n\s+acuerda.*)$"
        ),
    ),
]


# ---------------------------------------------------------------------------
# Public Helper Functions
# ---------------------------------------------------------------------------


def compute_sha256(pdf_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with pdf_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_es_price(raw: str | None) -> float | None:
    """Parse Spanish-formatted EUR price (e.g. '16', '7,5', '2.886,59', '1.425', '2700.00')."""
    if raw is None:
        return None
    s = re.sub(r"[€\s\u00a0]", "", str(raw).strip())
    if not s:
        return None
    # Handle occasional English decimal dot typo (1 or 2 decimals, no comma, e.g. '2700.00')
    if re.match(r"^\d+\.\d{1,2}$", s):
        try:
            return float(s)
        except ValueError:
            return None
    if not re.match(r"^\d{1,3}(?:\.\d{3})*(?:,\d+)?$|^\d+(?:,\d+)?$", s):
        return None
    try:
        return float(s.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def extract_criteria_codes(raw: str | None) -> list[str]:
    """Extract normalized RDL 1/2015 criteria codes from raw text, deduplicated in order.

    Returns canonical codes: 'a'..'f', 'Art. 92.2', 'Art. 93', 'Art. 96', 'Art. 96.2', 'Art. 98'.
    """
    if not raw:
        return []
    text = " ".join(str(raw).split())
    if not text:
        return []

    found: list[tuple[int, str]] = []

    # 1. Articles (match 92.2 and 96.2 before 96)
    article_spans: list[tuple[int, int]] = []
    for m in CRITERIA_ARTICLE_RE.finditer(text):
        num = m.group(1)
        found.append((m.start(), f"Art. {num}"))
        article_spans.append((m.start(), m.end()))

    # Also handle plural lists like "artículos 93, 96 y 98"
    plural_re = re.compile(
        r"(?i)\bart[ií]culos\s+((?:(?:92\.2|96\.2|93|96|98)(?:\s*,\s*|\s+y\s+)?)+)"
    )
    for m in plural_re.finditer(text):
        for nm in re.finditer(r"92\.2|96\.2|93|96|98", m.group(1)):
            found.append((m.start(1) + nm.start(), f"Art. {nm.group(0)}"))
        article_spans.append((m.start(), m.end()))

    # 2. Letters with closing parenthesis: a), b), c), d), e), f)
    for m in CRITERIA_LETTER_PAREN_RE.finditer(text):
        found.append((m.start(), m.group(1).lower()))

    # 3. If no matches yet and the string is a compact criteria string (e.g. "a, c y d" or "e"),
    #    extract standalone letters a-f.
    if not found and len(text) <= 25:
        stripped = re.sub(r"(?i)\b(?:y|o|art\.?|92\.1)\b", " ", text)
        tokens = re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ0-9]+", stripped)
        if tokens and all(len(t) == 1 and t.lower() in "abcdef" for t in tokens):
            for m in CRITERIA_STANDALONE_LETTERS_RE.finditer(text):
                found.append((m.start(), m.group(1).lower()))

    found.sort(key=lambda item: item[0])
    result: list[str] = []
    seen: set[str] = set()
    for _, code in found:
        if code not in seen:
            seen.add(code)
            result.append(code)
    return result


def decompose_atc(atc_code: str | None) -> dict[str, str | None]:
    """Decompose a canonical 7-character WHO ATC code into levels 1–5."""
    empty: dict[str, str | None] = {
        "atc_level1": None,
        "atc_level2": None,
        "atc_level3": None,
        "atc_level4": None,
        "atc_level5": None,
    }
    if not atc_code:
        return empty
    code = atc_code.strip().upper()
    if not re.match(r"^[A-Z]\d{2}[A-Z]{2}\d{2}$", code):
        return empty
    return {
        "atc_level1": code[:1],
        "atc_level2": code[:3],
        "atc_level3": code[:4],
        "atc_level4": code[:5],
        "atc_level5": code[:7],
    }


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _normalize_name(name: str) -> str:
    """Normalize medicine heading for TOC vs body comparison."""
    s = name.replace("®", "").replace("™", "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def _clean_medicine_heading(raw: str) -> str:
    """Remove trailing leader dots and excessive whitespace from a medicine heading."""
    s = re.sub(r"\s*\.{2,}\s*\d*\s*$", "", raw)
    s = " ".join(s.split()).strip(" .")
    return s


def _map_category_letter(letter: str) -> CategoryType:
    mapping: dict[str, CategoryType] = {
        "a": "new_medicine",
        "b": "new_indication",
        "c": "offer_alteration",
        "d": "allegations",
    }
    return mapping.get(letter.lower(), "unknown")


def _map_category_label(label: str) -> CategoryType:
    low = label.lower()
    if "nuevo" in low and "medicamento" in low:
        return "new_medicine"
    if "indicaci" in low:
        return "new_indication"
    if "alteraci" in low or "oferta" in low:
        return "offer_alteration"
    if "alegaci" in low:
        return "allegations"
    return "unknown"


def _is_running_header_line(text: str, y0: float, page_num: int) -> bool:
    """Return True if a text line is part of the Ministry running header."""
    s = " ".join(text.split()).strip()
    if not s:
        return True
    if y0 < 105:
        upper = s.upper()
        if upper in HEADER_NOISE_PATTERNS:
            return True
        if s == str(page_num):
            return True
        if (
            "SECRETARIA DE ESTADO" in upper
            or "SECRETARIA GENERAL DE SANIDAD" in upper
            or upper == "MINISTERIO DE SANIDAD"
        ):
            return True
    return False


def _is_header_table(rows: list[list[str | None]], bbox: tuple[float, float, float, float]) -> bool:
    """Return True if a PyMuPDF detected table is actually the page running header."""
    flat = " ".join(
        " ".join((c or "").split()) for r in rows for c in r if c
    ).upper()
    if not flat:
        return True
    if bbox[1] < 105 and (
        "SECRETARIA DE ESTADO" in flat
        or "SECRETARIA GENERAL DE SANIDAD" in flat
        or "MINISTERIO DE SANIDAD" in flat
    ):
        # Double-check it has no 6-digit CN
        if not re.search(r"\b\d{6}\b", flat):
            return True
    return False


def _is_era1_medicine_name(candidate: str) -> bool:
    """Heuristic to distinguish Era 1 medicine headings from Spanish prose starting with 'o '."""
    s = " ".join(candidate.split()).strip()
    if not s or len(s) > 100:
        return False
    # Reject table header words
    if s.upper() in ("LABORATORIO", "MEDICAMENTO", "FORMATO", "CN"):
        return False
    # Reject lines ending with sentence punctuation or containing lowercase prose words
    letters = [ch for ch in s if ch.isalpha()]
    if len(letters) < 2:
        return False
    upper_count = sum(1 for ch in letters if ch.isupper())
    # Era 1 medicine headings are UPPERCASE (allow occasional ® or mg/ml or EFG)
    return (upper_count / len(letters)) >= 0.75


def _parse_session_metadata(
    doc: pymupdf.Document,
    pdf_path: Path,
    session_number_hint: int | None,
) -> tuple[int, str | None, str | None, str | None]:
    """Extract (session_number, session_date_iso, session_date_raw, title) from page 1."""
    page1_text = doc[0].get_text("text") if len(doc) > 0 else ""
    session_number: int | None = None
    session_date: str | None = None
    session_date_raw: str | None = None

    m = SESSION_META_RE.search(page1_text)
    if m:
        session_number = int(m.group(1))
        day = int(m.group(2))
        month_name = m.group(3).lower()
        year = int(m.group(4))
        session_date_raw = f"{m.group(2)} de {m.group(3)} de {m.group(4)}"
        month = SPANISH_MONTHS.get(month_name)
        if month:
            session_date = f"{year:04d}-{month:02d}-{day:02d}"
    else:
        m2 = REUNIDA_DATE_RE.search(page1_text)
        if m2:
            day = int(m2.group(1))
            month_name = m2.group(2).lower()
            year = int(m2.group(3))
            session_date_raw = f"{m2.group(1)} de {m2.group(2)} de {m2.group(3)}"
            month = SPANISH_MONTHS.get(month_name)
            if month:
                session_date = f"{year:04d}-{month:02d}-{day:02d}"

    if session_number is None:
        if session_number_hint is not None:
            session_number = session_number_hint
        else:
            fm = FILENAME_SESSION_RE.search(pdf_path.name)
            if fm:
                session_number = int(fm.group(1))
            else:
                # Fallback: any 3-digit number in filename
                digits = re.search(r"(\d{3})", pdf_path.name)
                session_number = int(digits.group(1)) if digits else 0

    title = f"Acuerdos CIPM {session_number}" if session_number else pdf_path.stem
    return session_number, session_date, session_date_raw, title


def _detect_template_era(doc: pymupdf.Document) -> Literal["era1", "era2"]:
    """Detect whether PDF follows Era 1 (2019–2021) or Era 2 (2023–2026) template."""
    for idx in range(min(5, len(doc))):
        txt = doc[idx].get_text("text")
        for line in txt.splitlines():
            s = line.strip()
            if s.lower() == "contenido":
                return "era2"
            if re.match(r"(?i)^1\)\s*Acuerdos\s+de\s+Precio", s):
                return "era2"
    return "era1"


@dataclass
class _RawExpediente:
    decision: DecisionType
    category: CategoryType
    subcategory: str | None
    medicine_heading: str
    source_page: int
    lines: list[str] = field(default_factory=list)
    tables: list[tuple[int, list[list[str | None]]]] = field(default_factory=list)


def _extract_page_items(
    doc: pymupdf.Document,
) -> list[tuple[int, float, str, object]]:
    """Extract ordered stream of (page_num, y0, kind, payload) across all pages.

    `kind` is either "line" (payload: str) or "table" (payload: list[list[str | None]]).
    Text lines inside detected presentation tables and running page headers are excluded.
    """
    stream: list[tuple[int, float, str, object]] = []

    for pno in range(1, len(doc) + 1):
        page = doc[pno - 1]
        page_items: list[tuple[float, float, str, object]] = []

        # 1. Extract tables via PyMuPDF
        table_bboxes: list[tuple[float, float, float, float]] = []
        try:
            finder = page.find_tables()
            tables = finder.tables if finder else []
        except Exception:
            tables = []

        for tbl in tables:
            bbox = tuple(tbl.bbox)
            rows = tbl.extract()
            if _is_header_table(rows, bbox):
                continue
            table_bboxes.append(bbox)
            page_items.append((bbox[1], bbox[0], "table", rows))

        # 2. Extract text lines outside table bboxes and running headers
        text_dict = page.get_text("dict")
        for block in text_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                lbbox = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
                lx0, ly0, lx1, ly1 = lbbox
                cy = (ly0 + ly1) / 2.0
                cx = (lx0 + lx1) / 2.0

                raw_text = "".join(span.get("text", "") for span in line.get("spans", []))
                clean_text = " ".join(raw_text.split()).strip()
                if not clean_text:
                    continue
                if _is_running_header_line(clean_text, ly0, pno):
                    continue

                # Skip if line center falls inside any presentation table bbox,
                # UNLESS the line is an expediente metadata label accidentally absorbed
                # into the table's outer border (e.g., Rezdiffra p.44 Principio activo).
                in_table = False
                for tx0, ty0, tx1, ty1 in table_bboxes:
                    if (tx0 - 2.0) <= cx <= (tx1 + 2.0) and (ty0 - 2.0) <= cy <= (ty1 + 2.0):
                        in_table = True
                        break
                if in_table and not any(pat.match(clean_text) for _, pat in LABEL_PATTERNS):
                    continue

                page_items.append((ly0, lx0, "line", clean_text))

        # Sort items on page by (y0, x0)
        page_items.sort(key=lambda item: (round(item[0], 1), round(item[1], 1)))
        for y0, _, kind, payload in page_items:
            stream.append((pno, y0, kind, payload))

    return stream


def _parse_toc(
    stream: list[tuple[int, float, str, object]],
) -> tuple[bool, list[str], int]:
    """Parse Era 2 'Contenido' TOC and return (toc_detected, toc_items, body_start_idx)."""
    toc_start: int | None = None
    for idx, (pno, _, kind, payload) in enumerate(stream):
        if pno > 5:
            break
        if kind == "line" and isinstance(payload, str) and payload.strip().lower() == "contenido":
            toc_start = idx
            break

    if toc_start is None:
        # No TOC: find body start directly
        for idx, (pno, _, kind, payload) in enumerate(stream):
            if pno >= 2 and kind == "line" and isinstance(payload, str):
                if DECISION_ACCEPTED_RE.match(payload) and not TOC_ENTRY_RE.match(payload):
                    return False, [], idx
        return False, [], 0

    toc_items: list[str] = []
    body_start_idx = toc_start + 1

    for idx in range(toc_start + 1, len(stream)):
        pno, _, kind, payload = stream[idx]
        if kind != "line" or not isinstance(payload, str):
            continue
        line = payload.strip()

        # Body begins at Decision 1 heading WITHOUT trailing page number
        if DECISION_ACCEPTED_RE.match(line) and not TOC_ENTRY_RE.match(line):
            body_start_idx = idx
            break

        m_toc = TOC_ENTRY_RE.match(line)
        if not m_toc:
            continue

        entry = m_toc.group(1).strip()
        # Skip decision and category headings
        if DECISION_ACCEPTED_RE.match(entry) or DECISION_DENIED_RE.match(entry):
            continue
        if ERA2_CATEGORY_RE.match(entry):
            continue

        # Medicine heading in TOC (Roman numeral 1..49)
        if ROMAN_VALID_RE.match(entry):
            m_med = ERA2_MEDICINE_RE.match(entry)
            if m_med:
                med_name = _clean_medicine_heading(m_med.group(1))
                if med_name:
                    toc_items.append(med_name)

    return True, toc_items, body_start_idx


def _segment_body(
    stream: list[tuple[int, float, str, object]],
    body_start_idx: int,
    era: Literal["era1", "era2"],
) -> list[_RawExpediente]:
    """Segment the document body stream into raw expediente blocks."""
    expedientes: list[_RawExpediente] = []
    current_decision: DecisionType = "accepted"
    current_category: CategoryType = "unknown"
    current_subcategory: str | None = None
    current_exp: _RawExpediente | None = None

    i = body_start_idx
    n = len(stream)
    while i < n:
        pno, _, kind, payload = stream[i]

        if kind == "table":
            if current_exp is not None and isinstance(payload, list):
                current_exp.tables.append((pno, payload))
            i += 1
            continue

        assert isinstance(payload, str)
        line = payload.strip()
        if not line:
            i += 1
            continue

        # 1. Decision headings (including split 2-line Era 1 headings like '2.' + 'ACUERDOS DENEGATORIOS')
        if DECISION_ACCEPTED_RE.match(line):
            current_decision = "accepted"
            current_category = "unknown"
            current_subcategory = None
            current_exp = None
            i += 1
            continue

        if DECISION_DENIED_RE.match(line):
            current_decision = "denied"
            current_category = "unknown"
            current_subcategory = None
            current_exp = None
            i += 1
            continue

        if era == "era1" and line in ("1.", "1)", "2.", "2)") and i + 1 < n and stream[i + 1][2] == "line":
            combined_dec = f"{line} {str(stream[i + 1][3]).strip()}"
            if DECISION_ACCEPTED_RE.match(combined_dec):
                current_decision = "accepted"
                current_category = "unknown"
                current_subcategory = None
                current_exp = None
                i += 2
                continue
            if DECISION_DENIED_RE.match(combined_dec):
                current_decision = "denied"
                current_category = "unknown"
                current_subcategory = None
                current_exp = None
                i += 2
                continue

        # 2. Category headings (ALWAYS check before Roman numerals!)
        m_cat2 = ERA2_CATEGORY_RE.match(line)
        if m_cat2:
            current_category = _map_category_letter(m_cat2.group(1))
            current_subcategory = None
            current_exp = None
            i += 1
            continue

        m_cat1 = ERA1_CATEGORY_FULL_RE.match(line)
        if m_cat1:
            current_category = _map_category_letter(m_cat1.group(1))
            current_subcategory = None
            current_exp = None
            i += 1
            continue

        if era == "era1":
            m_letter_only = ERA1_CATEGORY_LETTER_ONLY_RE.match(line)
            if m_letter_only and i + 1 < n and stream[i + 1][2] == "line":
                next_line = str(stream[i + 1][3]).strip()
                if ERA1_CATEGORY_LABEL_ONLY_RE.match(next_line):
                    current_category = _map_category_letter(m_letter_only.group(1))
                    current_subcategory = None
                    current_exp = None
                    i += 2
                    continue

            m_sub = ERA1_SUBCATEGORY_RE.match(line)
            if m_sub:
                current_category = "new_medicine"
                current_subcategory = m_sub.group(1)
                current_exp = None
                i += 1
                continue

        # 3. Medicine headings
        if era == "era2":
            if ROMAN_VALID_RE.match(line):
                m_med = ERA2_MEDICINE_RE.match(line)
                if m_med:
                    med_name = _clean_medicine_heading(m_med.group(1))
                    if med_name:
                        current_exp = _RawExpediente(
                            decision=current_decision,
                            category=current_category,
                            subcategory=current_subcategory,
                            medicine_heading=med_name,
                            source_page=pno,
                        )
                        expedientes.append(current_exp)
                        i += 1
                        continue
            # Handle Era 2 medicine heading where Ministry omitted Roman numeral prefix
            # (e.g. 'Sirturo® .....................................................................')
            m_dots = re.match(r"^([^\.]{2,90}?)\s*\.{5,}\s*$", line)
            if m_dots and not any(pat.match(line) for _, pat in LABEL_PATTERNS):
                med_name = _clean_medicine_heading(m_dots.group(1))
                if med_name:
                    current_exp = _RawExpediente(
                        decision=current_decision,
                        category=current_category,
                        subcategory=current_subcategory,
                        medicine_heading=med_name,
                        source_page=pno,
                    )
                    expedientes.append(current_exp)
                    i += 1
                    continue
        else:
            # Era 1: standalone "o" followed by uppercase medicine name
            if line == "o" and i + 1 < n and stream[i + 1][2] == "line":
                next_line = str(stream[i + 1][3]).strip()
                if _is_era1_medicine_name(next_line):
                    current_exp = _RawExpediente(
                        decision=current_decision,
                        category=current_category,
                        subcategory=current_subcategory,
                        medicine_heading=_clean_medicine_heading(next_line),
                        source_page=pno,
                    )
                    expedientes.append(current_exp)
                    i += 2
                    continue

            # Era 1: inline "o NAME"
            m_b = ERA1_BULLET_INLINE_RE.match(line)
            if m_b and _is_era1_medicine_name(m_b.group(1)):
                current_exp = _RawExpediente(
                    decision=current_decision,
                    category=current_category,
                    subcategory=current_subcategory,
                    medicine_heading=_clean_medicine_heading(m_b.group(1)),
                    source_page=pno,
                )
                expedientes.append(current_exp)
                i += 1
                continue

        # 4. Regular body line inside active expediente
        if current_exp is not None:
            current_exp.lines.append(line)

        i += 1

    return expedientes


def _is_table_header_row(cleaned_cells: list[str]) -> bool:
    """Return True if a cleaned table row is a header row."""
    joined = " ".join(cleaned_cells).upper()
    return any(marker in joined for marker in TABLE_HEADER_MARKERS)


def _extract_presentations(
    tables: list[tuple[int, list[list[str | None]]]],
) -> list[Presentation]:
    """Parse all presentation tables for a single expediente using CN-anchored row parsing.

    Handles phantom empty columns, header/body column shifts, vertically merged
    LABORATORIO and FORMATO cells, page-break continuations, and 0..3 price columns.
    """
    presentations: list[Presentation] = []
    last_lab: str | None = None
    last_format: str | None = None

    for pno, rows in tables:
        # Clean all rows and filter to data rows containing a 6-digit CN
        data_rows: list[tuple[list[str], int]] = []
        for raw_row in rows:
            cells = [" ".join((c or "").split()).strip() for c in raw_row]
            if not any(cells):
                continue
            # Anchor on 6-digit CN FIRST — header rows never contain a 6-digit CN,
            # whereas real data rows may contain lab names like 'LABORATORIOS SERVIER SL'.
            cn_idx = next((idx for idx, val in enumerate(cells) if CN_RE.match(val)), None)
            if cn_idx is None:
                continue
            data_rows.append((cells, cn_idx))

        if not data_rows:
            continue

        # Determine active (non-phantom) columns left of CN across this table
        min_cn_idx = min(cn_idx for _, cn_idx in data_rows)
        active_left_cols = [
            col_i
            for col_i in range(min_cn_idx)
            if any(cells[col_i] for cells, _ in data_rows)
        ]

        for cells, cn_idx in data_rows:
            cn = cells[cn_idx]

            # --- Left of CN: (laboratory, medicine_name, format_desc) ---
            lab: str | None = None
            med: str = ""
            fmt: str | None = None

            if len(active_left_cols) == 3 and max(active_left_cols) < cn_idx:
                c_lab, c_med, c_fmt = active_left_cols
                lab = cells[c_lab] or last_lab
                med = cells[c_med]
                fmt = cells[c_fmt] or last_format
            else:
                # Fallback when a continuation table has an entirely merged column
                left = cells[:cn_idx]
                non_empty = [c for c in left if c]
                if len(non_empty) >= 3:
                    lab = non_empty[0]
                    med = non_empty[1]
                    fmt = non_empty[2]
                elif len(non_empty) == 2:
                    # Check if first non-empty cell is in column 0 (likely lab + med) or later (med + fmt)
                    first_pos = next(idx for idx, val in enumerate(left) if val)
                    if first_pos == 0 and last_format and not left[-1]:
                        lab, med = non_empty[0], non_empty[1]
                        fmt = last_format
                    else:
                        lab = last_lab
                        med, fmt = non_empty[0], non_empty[1]
                elif len(non_empty) == 1:
                    lab = last_lab
                    med = non_empty[0]
                    fmt = last_format

            if lab:
                last_lab = lab
            if fmt:
                last_format = fmt

            if not med:
                continue

            # --- Right of CN: prices & criteria ---
            right = [c for c in cells[cn_idx + 1 :] if c]
            criteria_raw: str | None = None
            prices: list[float] = []

            if right:
                # Check if last cell is criteria (not a pure price)
                if parse_es_price(right[-1]) is None:
                    criteria_raw = right.pop()
                for val in right:
                    parsed_price = parse_es_price(val)
                    if parsed_price is not None:
                        prices.append(parsed_price)
                    elif criteria_raw is None:
                        criteria_raw = val

            pvl: float | None = None
            pvl_previous: float | None = None
            if len(prices) == 1:
                pvl = prices[0]
            elif len(prices) >= 2:
                pvl_previous = prices[0]
                pvl = prices[-1]

            criteria_codes = extract_criteria_codes(criteria_raw)

            presentations.append(
                Presentation(
                    cn=cn,
                    laboratory=lab,
                    medicine_name=med,
                    format_desc=fmt,
                    pvl=pvl,
                    pvl_previous=pvl_previous,
                    criteria_raw=criteria_raw,
                    criteria_codes=criteria_codes,
                    source_page=pno,
                )
            )

    return presentations


def _parse_active_ingredient_and_atc(
    raw_field: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Extract (active_ingredient, canonical_atc_code, atc_raw_if_malformed)."""
    if not raw_field:
        return None, None, None

    text = " ".join(raw_field.split()).strip()
    if not text:
        return None, None, None

    atc_code: str | None = None
    atc_raw: str | None = None
    cleaned = text

    m_canon = ATC_CANONICAL_RE.search(text)
    if m_canon:
        atc_code = m_canon.group(1).upper()
        cleaned = text[: m_canon.start()] + " " + text[m_canon.end() :]
    else:
        m_mal = ATC_MALFORMED_RE.search(text)
        if m_mal:
            atc_raw = m_mal.group(1).strip()
            cleaned = text[: m_mal.start()] + " " + text[m_mal.end() :]

    # Strip prefixes like "código ATC:", "ATC"
    cleaned = re.sub(r"(?i)\bc[oó]digo\s+ATC\s*:?", "", cleaned)
    cleaned = re.sub(r"(?i)\bATC\s*:?", "", cleaned)
    # Strip leading/trailing separators
    cleaned = re.sub(r"^[\s\-–—\.,:;]+|[\s\-–—,:;]+$", "", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        cleaned = None

    return cleaned, atc_code, atc_raw


def _extract_expediente_metadata(
    lines: list[str],
) -> dict[str, object]:
    """Parse labeled metadata blocks from an expediente's body lines."""
    sections: dict[str, list[str]] = {}
    current_key: str | None = None

    for line in lines:
        matched_label = False
        for key, pattern in LABEL_PATTERNS:
            m = pattern.match(line)
            if m:
                current_key = key
                rest = m.group(1).strip()
                sections.setdefault(key, [])
                if rest:
                    sections[key].append(rest)
                matched_label = True
                break
        if not matched_label and current_key is not None:
            sections[current_key].append(line)

    def _join(key: str) -> str | None:
        parts = sections.get(key)
        if not parts:
            return None
        text = " ".join(parts).strip()
        return text or None

    pa_raw = _join("principio_activo")
    active_ingredient, atc_code, atc_raw = _parse_active_ingredient_and_atc(pa_raw)

    auth_and_fin = _join("auth_and_fin_indication")
    authorized_indication = (
        _join("authorized_indication")
        or auth_and_fin
        or _join("generic_indication")
    )
    financed_indication = _join("financed_indication") or auth_and_fin
    target_indication = _join("target_indication")
    prescription_conditions = _join("prescription_conditions")
    resolution_text = _join("resolution")

    # Structured boolean flags
    combined = " ".join(
        part for part in (prescription_conditions, resolution_text) if part
    )
    combined_low = combined.lower()
    presc_low = (prescription_conditions or "").lower()

    has_visado: bool | None = None
    if "sin necesidad de visado" in combined_low or "sin visado" in combined_low:
        has_visado = False
    elif "visado" in combined_low:
        has_visado = True

    is_hospital_use: bool | None = None
    if prescription_conditions or resolution_text:
        if "uso hospitalario" in combined_low or re.search(
            r"\bUH\b", prescription_conditions or ""
        ):
            is_hospital_use = True
        elif prescription_conditions:
            is_hospital_use = False

    is_hospital_dispensing: bool | None = None
    if prescription_conditions or resolution_text:
        if (
            "servicios de farmacia de los hospitales" in combined_low
            or "diagnóstico hospitalario" in combined_low
            or "diagnostico hospitalario" in combined_low
            or "dispensación hospitalaria" in combined_low
            or "dispensacion hospitalaria" in combined_low
        ):
            is_hospital_dispensing = True
        elif prescription_conditions:
            is_hospital_dispensing = False

    has_seguimed: bool | None = None
    if resolution_text or prescription_conditions:
        if "seguimed" in combined_low:
            has_seguimed = True
        elif resolution_text:
            has_seguimed = False

    return {
        "active_ingredient": active_ingredient,
        "atc_code": atc_code,
        "atc_raw": atc_raw,
        "authorized_indication": authorized_indication,
        "financed_indication": financed_indication,
        "target_indication": target_indication,
        "prescription_conditions": prescription_conditions,
        "has_visado": has_visado,
        "is_hospital_use": is_hospital_use,
        "is_hospital_dispensing": is_hospital_dispensing,
        "has_seguimed": has_seguimed,
        "resolution_text": resolution_text,
    }


def _build_audit(
    *,
    session_number: int,
    era: Literal["era1", "era2"],
    toc_detected: bool,
    toc_items: list[str],
    expedientes: list[Expediente],
    pdf_sha256: str,
    source_url: str,
    extracted_at: str,
) -> ParsingAudit:
    """Compare TOC items against extracted body expedientes to produce ParsingAudit."""
    warnings: list[str] = []
    missing_from_body: list[str] = []
    extra_in_body: list[str] = []

    if toc_detected and toc_items:
        toc_norm_counter = Counter(_normalize_name(item) for item in toc_items)
        body_norm_counter = Counter(_normalize_name(e.medicine_heading) for e in expedientes)

        # Map normalized name back to original display string
        toc_display: dict[str, list[str]] = {}
        for item in toc_items:
            toc_display.setdefault(_normalize_name(item), []).append(item)
        body_display: dict[str, list[str]] = {}
        for e in expedientes:
            body_display.setdefault(_normalize_name(e.medicine_heading), []).append(
                e.medicine_heading
            )

        for norm, cnt in (toc_norm_counter - body_norm_counter).items():
            missing_from_body.extend(toc_display[norm][:cnt])
        for norm, cnt in (body_norm_counter - toc_norm_counter).items():
            extra_in_body.extend(body_display[norm][:cnt])

        extraction_rate: float | None = round(len(expedientes) / len(toc_items), 4)
        if missing_from_body:
            warnings.append(
                f"{len(missing_from_body)} TOC item(s) missing from body: {', '.join(missing_from_body[:5])}"
            )
        if extra_in_body:
            warnings.append(
                f"{len(extra_in_body)} extra body expediente(s) not in TOC: {', '.join(extra_in_body[:5])}"
            )
    else:
        extraction_rate = None

    malformed_atcs = [e.atc_raw for e in expedientes if e.atc_raw]
    if malformed_atcs:
        warnings.append(
            f"{len(malformed_atcs)} expediente(s) with non-canonical ATC code(s): {', '.join(malformed_atcs[:5])}"
        )

    return ParsingAudit(
        session_number=session_number,
        template_era=era,
        toc_detected=toc_detected,
        toc_items_count=len(toc_items),
        extracted_expedientes_count=len(expedientes),
        extraction_rate=extraction_rate,
        toc_items=toc_items,
        missing_from_body=missing_from_body,
        extra_in_body=extra_in_body,
        warnings=warnings,
        pdf_sha256=pdf_sha256,
        source_url=source_url,
        parser_version=PARSER_VERSION,
        extracted_at=extracted_at,
    )


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------


def parse_pdf(
    pdf_path: Path,
    source_url: str = "",
    session_number_hint: int | None = None,
) -> ParsedSession:
    """Parse a Spanish CIPM agreement PDF into a structured ParsedSession."""
    pdf_path = Path(pdf_path)
    pdf_sha256 = compute_sha256(pdf_path)
    extracted_at = datetime.now(timezone.utc).isoformat()

    with pymupdf.open(pdf_path) as doc:
        pdf_pages = len(doc)
        session_number, session_date, session_date_raw, title = _parse_session_metadata(
            doc, pdf_path, session_number_hint
        )
        era = _detect_template_era(doc)
        stream = _extract_page_items(doc)

    toc_detected, toc_items, body_start_idx = _parse_toc(stream)
    raw_expedientes = _segment_body(stream, body_start_idx, era)

    expedientes: list[Expediente] = []
    for idx, raw in enumerate(raw_expedientes, start=1):
        presentations = _extract_presentations(raw.tables)
        meta = _extract_expediente_metadata(raw.lines)

        atc_code = meta["atc_code"]
        assert atc_code is None or isinstance(atc_code, str)
        atc_levels = decompose_atc(atc_code)

        # Aggregate criteria codes from presentations + resolution text
        agg_criteria: list[str] = []
        seen_crit: set[str] = set()
        for pres in presentations:
            for code in pres.criteria_codes:
                if code not in seen_crit:
                    seen_crit.add(code)
                    agg_criteria.append(code)
        res_text = meta["resolution_text"]
        if isinstance(res_text, str):
            for code in extract_criteria_codes(res_text):
                if code not in seen_crit:
                    seen_crit.add(code)
                    agg_criteria.append(code)

        exp = Expediente(
            session_number=session_number,
            session_date=session_date,
            expediente_index=idx,
            medicine_heading=raw.medicine_heading,
            decision=raw.decision,
            category=raw.category,
            subcategory=raw.subcategory,
            active_ingredient=meta["active_ingredient"],  # type: ignore[arg-type]
            atc_code=atc_code,
            atc_raw=meta["atc_raw"],  # type: ignore[arg-type]
            atc_level1=atc_levels["atc_level1"],
            atc_level2=atc_levels["atc_level2"],
            atc_level3=atc_levels["atc_level3"],
            atc_level4=atc_levels["atc_level4"],
            atc_level5=atc_levels["atc_level5"],
            authorized_indication=meta["authorized_indication"],  # type: ignore[arg-type]
            financed_indication=meta["financed_indication"],  # type: ignore[arg-type]
            target_indication=meta["target_indication"],  # type: ignore[arg-type]
            prescription_conditions=meta["prescription_conditions"],  # type: ignore[arg-type]
            has_visado=meta["has_visado"],  # type: ignore[arg-type]
            is_hospital_use=meta["is_hospital_use"],  # type: ignore[arg-type]
            is_hospital_dispensing=meta["is_hospital_dispensing"],  # type: ignore[arg-type]
            has_seguimed=meta["has_seguimed"],  # type: ignore[arg-type]
            resolution_text=res_text if isinstance(res_text, str) else None,
            criteria_codes=agg_criteria,
            presentations=presentations,
            source_url=source_url,
            pdf_sha256=pdf_sha256,
            source_page=raw.source_page,
            parser_version=PARSER_VERSION,
            extracted_at=extracted_at,
        )
        expedientes.append(exp)

    audit = _build_audit(
        session_number=session_number,
        era=era,
        toc_detected=toc_detected,
        toc_items=toc_items,
        expedientes=expedientes,
        pdf_sha256=pdf_sha256,
        source_url=source_url,
        extracted_at=extracted_at,
    )

    accepted_count = sum(1 for e in expedientes if e.decision == "accepted")
    denied_count = sum(1 for e in expedientes if e.decision == "denied")
    presentations_count = sum(len(e.presentations) for e in expedientes)

    session = SessionRecord(
        session_number=session_number,
        session_date=session_date,
        session_date_raw=session_date_raw,
        title=title,
        source_url=source_url,
        pdf_sha256=pdf_sha256,
        pdf_pages=pdf_pages,
        template_era=era,
        parser_version=PARSER_VERSION,
        extracted_at=extracted_at,
        accepted_count=accepted_count,
        denied_count=denied_count,
        expedientes_count=len(expedientes),
        presentations_count=presentations_count,
        toc_items_count=audit.toc_items_count,
        extraction_rate=audit.extraction_rate,
    )

    return ParsedSession(session=session, expedientes=expedientes, audit=audit)
