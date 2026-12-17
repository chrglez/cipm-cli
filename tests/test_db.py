"""Tests for the SQLite + FTS5 storage layer (CipmDatabase)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cipm_cli.db import CipmDatabase
from cipm_cli.models import ParsedSession


def test_schema_and_idempotent_upsert(
    tmp_path: Path, parsed_275: ParsedSession
) -> None:
    db_path = tmp_path / "test.db"
    with CipmDatabase(db_path) as db:
        assert db.has_session(275) is False

        db.upsert_parsed_session(parsed_275)
        assert db.has_session(275) is True
        assert db.has_session(275, pdf_sha256=parsed_275.session.pdf_sha256) is True
        assert db.has_session(275, pdf_sha256="0" * 64) is False

        first_stats = db.get_stats()
        assert first_stats["summary"]["sessions_count"] == 1
        assert first_stats["summary"]["expedientes_count"] == 36
        assert first_stats["summary"]["presentations_count"] == parsed_275.session.presentations_count

        # Upsert again -> counts must remain identical (no duplicates)
        db.upsert_parsed_session(parsed_275)
        second_stats = db.get_stats()
        assert second_stats == first_stats

        # Verify session detail hydration
        detail = db.get_session_detail(275)
        assert detail is not None
        assert detail["session"]["session_number"] == 275
        assert len(detail["expedientes"]) == 36
        assert detail["audit"]["extraction_rate"] == 1.0
        assert db.get_session_detail(9999) is None


def test_fts5_and_faceted_search(cache_dir: Path) -> None:
    with CipmDatabase(cache_dir / "cipm.db") as db:
        # FTS5 full-text search
        fts_hits = db.search(query="Quadrixam")
        assert len(fts_hits) == 1
        assert fts_hits[0]["session_number"] == 275
        assert fts_hits[0]["atc_code"] == "C09BX06"

        # Filter by 6-digit CN
        cn_hits = db.search(cn="673372")
        assert len(cn_hits) >= 1
        assert any("cisplatino" in h["medicine_heading"].lower() for h in cn_hits)

        # Filter by ATC prefix and ATC level 1
        atc_hits = db.search(atc="L01FF", session=275)
        assert len(atc_hits) >= 1
        assert all((h["atc_code"] or "").startswith("L01FF") for h in atc_hits)

        atc1_hits = db.search(atc_level1="L", session=275)
        assert len(atc1_hits) >= 1
        assert all(h["atc_level1"] == "L" for h in atc1_hits)

        # Filter by laboratory
        lab_hits = db.search(lab="SERVIER", session=275)
        assert len(lab_hits) >= 1
        assert all(
            any("servier" in (p["laboratory"] or "").lower() for p in h["presentations"])
            for h in lab_hits
        )

        # Filter by decision and category
        denied_hits = db.search(decision="denied", session=275)
        assert len(denied_hits) == 9
        assert all(h["decision"] == "denied" for h in denied_hits)

        cat_hits = db.search(category="offer_alteration", session=275)
        assert len(cat_hits) >= 2
        assert all(h["category"] == "offer_alteration" for h in cat_hits)

        # Filter by legal criterion (normalized)
        crit_hits = db.search(criteria="96.2", session=275)
        assert len(crit_hits) >= 2
        assert any("cisplatino" in h["medicine_heading"].lower() for h in crit_hits)

        crit_e_hits = db.search(criteria="e)", session=275)
        assert any("quadrixam" in h["medicine_heading"].lower() for h in crit_e_hits)


def test_longitudinal_history_opdivo(cache_dir: Path) -> None:
    with CipmDatabase(cache_dir / "cipm.db") as db:
        history = db.get_history("Opdivo")
        sessions_seen = [h["session_number"] for h in history]
        # Chronological ascending order across sessions 191, 235, 275
        assert sessions_seen == sorted(sessions_seen)
        assert 191 in sessions_seen
        assert 235 in sessions_seen
        assert 275 in sessions_seen
        assert len(history) >= 4

        # CN-based history lookup
        cn_history = db.get_history("706934")
        assert len(cn_history) >= 2
        assert [h["session_number"] for h in cn_history] == sorted(
            h["session_number"] for h in cn_history
        )

        assert db.get_history("nonexistentdrugxyz999") == []


def test_get_stats_all_groupings(cache_dir: Path) -> None:
    with CipmDatabase(cache_dir / "cipm.db") as db:
        overall = db.get_stats()
        assert overall["summary"]["sessions_count"] == 5
        assert overall["summary"]["expedientes_count"] > 100
        assert 0.0 < overall["summary"]["acceptance_rate"] < 1.0
        assert "breakdown" not in overall

        for dim in ("atc1", "category", "criteria", "session"):
            grouped = db.get_stats(by=dim)
            assert grouped["by"] == dim
            assert isinstance(grouped["breakdown"], list)
            assert len(grouped["breakdown"]) > 0

        by_session = db.get_stats(by="session")
        assert [row["session_number"] for row in by_session["breakdown"]] == [
            275,
            253,
            235,
            210,
            191,
        ]

        with pytest.raises(ValueError, match="Unsupported stats grouping"):
            db.get_stats(by="invalid_dim")


def test_cima_cache_roundtrip(tmp_path: Path) -> None:
    with CipmDatabase(tmp_path / "cima.db") as db:
        assert db.get_cima_cache("706934") is None

        payload = {
            "cn": "706934",
            "found": True,
            "nregistro": "1151014001",
            "nombre": "OPDIVO 10 MG/ML CONCENTRADO PARA SOLUCION PARA PERFUSION",
            "fetched_at": "2026-12-16T00:00:00Z",
        }
        db.put_cima_cache("706934", payload)
        cached = db.get_cima_cache("706934")
        assert cached is not None
        assert cached["nregistro"] == "1151014001"
        assert cached["found"] is True

        # Update existing CN
        updated = {**payload, "comerc": True}
        db.put_cima_cache("706934", updated)
        cached2 = db.get_cima_cache("706934")
        assert cached2 is not None
        assert cached2["comerc"] is True
