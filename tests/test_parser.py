"""Unit and integration tests for the PyMuPDF CIPM agreement parser (Era 1 & Era 2)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cipm_cli import PARSER_VERSION
from cipm_cli.models import ParsedSession
from cipm_cli.parser import (
    compute_sha256,
    decompose_atc,
    extract_criteria_codes,
    parse_es_price,
)


# ---------------------------------------------------------------------------
# Pure Helper Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("16", 16.0),
        ("7,5", 7.5),
        ("2,23", 2.23),
        ("2.886,59", 2886.59),
        ("1.425", 1425.0),
        ("1.425,00 €", 1425.0),
        ("2700.00", 2700.0),
        (" 198,90\u00a0€ ", 198.9),
        ("", None),
        ("   ", None),
        (None, None),
        ("N/A", None),
        ("Sin precio", None),
    ],
)
def test_parse_es_price(raw: str | None, expected: float | None) -> None:
    assert parse_es_price(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("e)", ["e"]),
        ("e", ["e"]),
        ("a) y c)", ["a", "c"]),
        ("a, c y d", ["a", "c", "d"]),
        ("c), d), e)", ["c", "d", "e"]),
        ("Art. 96.2", ["Art. 96.2"]),
        ("Artículo 96.2 del RDL 1/2015", ["Art. 96.2"]),
        ("artículos 93, 96 y 98", ["Art. 93", "Art. 96", "Art. 98"]),
        ("Art. 92.2 y c)", ["Art. 92.2", "c"]),
        ("c) y c)", ["c"]),  # deduplicated
        ("", []),
        (None, []),
        ("Sin criterios aplicables en este texto largo", []),
    ],
)
def test_extract_criteria_codes(raw: str | None, expected: list[str]) -> None:
    assert extract_criteria_codes(raw) == expected


def test_decompose_atc_valid() -> None:
    assert decompose_atc("C09BX06") == {
        "atc_level1": "C",
        "atc_level2": "C09",
        "atc_level3": "C09B",
        "atc_level4": "C09BX",
        "atc_level5": "C09BX06",
    }
    assert decompose_atc(" l01ff01 ") == {
        "atc_level1": "L",
        "atc_level2": "L01",
        "atc_level3": "L01F",
        "atc_level4": "L01FF",
        "atc_level5": "L01FF01",
    }


@pytest.mark.parametrize("bad_code", [None, "", "C09", "INVALID", "1234567"])
def test_decompose_atc_invalid(bad_code: str | None) -> None:
    assert decompose_atc(bad_code) == {
        "atc_level1": None,
        "atc_level2": None,
        "atc_level3": None,
        "atc_level4": None,
        "atc_level5": None,
    }


# ---------------------------------------------------------------------------
# Session 275 (Era 2) Deep Verification
# ---------------------------------------------------------------------------


def test_session_275_completeness_and_audit(
    parsed_275: ParsedSession, fixtures_dir: Path
) -> None:
    pdf_path = fixtures_dir / "Acuerdos_CIPM_275_.pdf"
    expected_sha = compute_sha256(pdf_path)

    assert parsed_275.session.session_number == 275
    assert parsed_275.session.template_era == "era2"
    assert parsed_275.session.expedientes_count == 36
    assert len(parsed_275.expedientes) == 36
    assert parsed_275.audit.toc_detected is True
    assert parsed_275.audit.toc_items_count == 36
    assert parsed_275.audit.extracted_expedientes_count == 36
    assert parsed_275.audit.extraction_rate == 1.0
    assert parsed_275.audit.missing_from_body == []
    assert parsed_275.audit.extra_in_body == []

    # Scientific traceability & audit fields
    assert parsed_275.session.pdf_sha256 == expected_sha
    assert parsed_275.audit.pdf_sha256 == expected_sha
    assert parsed_275.session.parser_version == PARSER_VERSION
    assert parsed_275.audit.parser_version == PARSER_VERSION
    parsed_ts = datetime.fromisoformat(parsed_275.session.extracted_at)
    assert parsed_ts.tzinfo == timezone.utc
    for exp in parsed_275.expedientes:
        assert exp.pdf_sha256 == expected_sha
        assert exp.source_page >= 1
        assert exp.parser_version == PARSER_VERSION
        assert datetime.fromisoformat(exp.extracted_at).tzinfo == timezone.utc
        assert exp.source_url.startswith("https://")


def test_session_275_quadrixam(parsed_275: ParsedSession) -> None:
    matches = [e for e in parsed_275.expedientes if "quadrixam" in e.medicine_heading.lower()]
    assert len(matches) == 1
    exp = matches[0]

    assert exp.decision == "accepted"
    assert exp.category == "new_medicine"
    assert exp.atc_code == "C09BX06"
    assert exp.atc_level1 == "C"
    assert exp.atc_level2 == "C09"
    assert exp.atc_level3 == "C09B"
    assert exp.atc_level4 == "C09BX"
    assert exp.atc_level5 == "C09BX06"
    assert exp.criteria_codes == ["e"]

    assert len(exp.presentations) == 3
    by_cn = {p.cn: p for p in exp.presentations}
    assert set(by_cn.keys()) == {"770716", "770717", "770718"}
    assert by_cn["770716"].pvl == 16.0
    assert by_cn["770717"].pvl == 21.0
    assert by_cn["770718"].pvl == 21.0

    # Forward-filled laboratory across merged cells
    labs = {p.laboratory for p in exp.presentations}
    assert len(labs) == 1
    lab = next(iter(labs))
    assert lab is not None and "SERVIER" in lab.upper()
    for p in exp.presentations:
        assert p.criteria_codes == ["e"]


def test_session_275_cisplatino_price_revision(parsed_275: ParsedSession) -> None:
    matches = [
        e for e in parsed_275.expedientes if "cisplatino" in e.medicine_heading.lower()
    ]
    assert len(matches) == 1
    exp = matches[0]

    assert exp.decision == "accepted"
    assert exp.category == "offer_alteration"
    assert exp.criteria_codes == ["Art. 96.2"]
    assert len(exp.presentations) == 1
    pres = exp.presentations[0]
    assert pres.cn == "673372"
    assert pres.pvl_previous == 2.23
    assert pres.pvl == 7.5
    assert pres.criteria_codes == ["Art. 96.2"]


def test_session_275_fosfomicina_multipage_table(parsed_275: ParsedSession) -> None:
    matches = [
        e for e in parsed_275.expedientes if "fosfomicina" in e.medicine_heading.lower()
    ]
    assert len(matches) == 1
    exp = matches[0]

    assert exp.decision == "accepted"
    assert exp.category == "offer_alteration"
    assert len(exp.presentations) == 11
    pages = {p.source_page for p in exp.presentations}
    assert 28 in pages and 29 in pages
    for p in exp.presentations:
        assert re.match(r"^\d{6}$", p.cn)
        assert p.pvl is not None
        assert p.pvl_previous is not None


def test_session_275_rezdiffra_denied(parsed_275: ParsedSession) -> None:
    matches = [
        e for e in parsed_275.expedientes if "rezdiffra" in e.medicine_heading.lower()
    ]
    assert len(matches) == 1
    exp = matches[0]

    assert exp.decision == "denied"
    assert exp.criteria_codes == ["d"]
    assert len(exp.presentations) == 3

    labs = {p.laboratory for p in exp.presentations}
    formats = {p.format_desc for p in exp.presentations}
    assert len(labs) == 1 and next(iter(labs)) is not None
    assert "MADRIGAL" in next(iter(labs)).upper()
    assert len(formats) == 1 and next(iter(formats)) is not None
    for p in exp.presentations:
        assert p.pvl is None
        assert p.criteria_codes == ["d"]


# ---------------------------------------------------------------------------
# Era 2 (253, 235) and Era 1 (210, 191) Regression Tests
# ---------------------------------------------------------------------------


def test_era2_session_253(parsed_253: ParsedSession) -> None:
    assert parsed_253.session.session_number == 253
    assert parsed_253.session.template_era == "era2"
    assert parsed_253.audit.toc_detected is True
    assert parsed_253.audit.extraction_rate == 1.0
    assert parsed_253.session.expedientes_count >= 25
    assert parsed_253.session.presentations_count >= 30


def test_era2_session_235_and_briviact_stepped_prices(parsed_235: ParsedSession) -> None:
    assert parsed_235.session.session_number == 235
    assert parsed_235.session.template_era == "era2"
    assert parsed_235.audit.toc_detected is True
    assert parsed_235.audit.extraction_rate == 1.0

    matches = [
        e for e in parsed_235.expedientes if "briviact" in e.medicine_heading.lower()
    ]
    assert len(matches) == 1
    briviact = matches[0]
    assert briviact.decision == "accepted"
    assert len(briviact.presentations) == 10
    # Verify stepped price revisions extracted both previous and new PVL
    revised = [p for p in briviact.presentations if p.pvl_previous is not None and p.pvl is not None]
    assert len(revised) == 10
    by_cn = {p.cn: p for p in briviact.presentations}
    assert by_cn["710029"].pvl_previous == 96.0
    assert by_cn["710029"].pvl == 76.8


def test_era1_session_210(parsed_210: ParsedSession) -> None:
    assert parsed_210.session.session_number == 210
    assert parsed_210.session.template_era == "era1"
    assert parsed_210.session.session_date == "2021-03-03"
    assert parsed_210.audit.toc_detected is False
    assert parsed_210.session.expedientes_count >= 25
    assert parsed_210.session.accepted_count > 0
    assert parsed_210.session.denied_count > 0
    assert parsed_210.session.presentations_count >= 45


def test_era1_session_191(parsed_191: ParsedSession) -> None:
    assert parsed_191.session.session_number == 191
    assert parsed_191.session.template_era == "era1"
    assert parsed_191.session.session_date == "2019-05-30"
    assert parsed_191.audit.toc_detected is False
    assert parsed_191.session.expedientes_count >= 20
    assert parsed_191.session.accepted_count > 0
    assert parsed_191.session.denied_count > 0
    assert parsed_191.session.presentations_count >= 40
