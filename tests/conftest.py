"""Shared pytest fixtures for cipm-cli test suites."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cipm_cli.db import CipmDatabase
from cipm_cli.models import ParsedSession
from cipm_cli.parser import parse_pdf

FIXTURES_DIR = Path(__file__).parent / "fixtures"

FIXTURE_PDFS: dict[int, str] = {
    275: "Acuerdos_CIPM_275_.pdf",
    253: "ACUERDOS_CIPM_253.pdf",
    235: "ACUERDOS_CIPM_235.pdf",
    210: "ACUERDOS_CIPM_210_3_marzo_2021_web.pdf",
    191: "ACUERDOS_DE_LA_CIPM_191_web.pdf",
}


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture(scope="session")
def parsed_sessions() -> dict[int, ParsedSession]:
    """Parse all 5 fixture PDFs once per pytest session."""
    results: dict[int, ParsedSession] = {}
    for session_num, filename in FIXTURE_PDFS.items():
        pdf_path = FIXTURES_DIR / filename
        assert pdf_path.exists(), f"Missing fixture PDF: {pdf_path}"
        results[session_num] = parse_pdf(
            pdf_path,
            source_url=f"https://www.sanidad.gob.es/fixtures/{filename}",
            session_number_hint=session_num,
        )
    return results


@pytest.fixture(scope="session")
def parsed_275(parsed_sessions: dict[int, ParsedSession]) -> ParsedSession:
    return parsed_sessions[275]


@pytest.fixture(scope="session")
def parsed_253(parsed_sessions: dict[int, ParsedSession]) -> ParsedSession:
    return parsed_sessions[253]


@pytest.fixture(scope="session")
def parsed_235(parsed_sessions: dict[int, ParsedSession]) -> ParsedSession:
    return parsed_sessions[235]


@pytest.fixture(scope="session")
def parsed_210(parsed_sessions: dict[int, ParsedSession]) -> ParsedSession:
    return parsed_sessions[210]


@pytest.fixture(scope="session")
def parsed_191(parsed_sessions: dict[int, ParsedSession]) -> ParsedSession:
    return parsed_sessions[191]


@pytest.fixture(scope="session")
def seed_cache_dir(
    tmp_path_factory: pytest.TempPathFactory,
    parsed_sessions: dict[int, ParsedSession],
) -> Path:
    """Session-scoped cache directory containing a pre-populated cipm.db."""
    cache_dir = tmp_path_factory.mktemp("cipm_seed_cache")
    db_path = cache_dir / "cipm.db"
    with CipmDatabase(db_path) as db:
        for session_num in sorted(parsed_sessions):
            db.upsert_parsed_session(parsed_sessions[session_num])
    return cache_dir


@pytest.fixture()
def cache_dir(tmp_path: Path, seed_cache_dir: Path) -> Path:
    """Isolated per-test copy of the pre-populated cache directory."""
    dest = tmp_path / "cache"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(seed_cache_dir / "cipm.db", dest / "cipm.db")
    return dest
