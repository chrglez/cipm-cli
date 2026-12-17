"""Tests for CSV and Parquet relational dataset exports."""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pyarrow.parquet as pq

from cipm_cli.db import CipmDatabase
from cipm_cli.exporter import EXPORT_TABLES


def _run_export(fmt: str, out_dir: Path, cache_dir: Path) -> dict:
    env = os.environ.copy()
    env["CIPM_CACHE_DIR"] = str(cache_dir)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "cipm_cli.cli",
            "export",
            "--format",
            fmt,
            "--out",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "\x1b" not in proc.stdout
    return json.loads(proc.stdout)


def test_export_csv_integrity(cache_dir: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "export_csv"
    manifest = _run_export("csv", out_dir, cache_dir)

    assert manifest["format"] == "csv"
    assert len(manifest["tables"]) == 5

    with CipmDatabase(cache_dir / "cipm.db") as db:
        for table_name in EXPORT_TABLES:
            csv_path = out_dir / f"{table_name}.csv"
            assert csv_path.exists(), f"Missing exported file {csv_path}"

            with csv_path.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))

            _, db_rows = db.iter_table_rows(table_name)
            assert len(rows) == len(db_rows)

        # Verify expanded ATC hierarchy columns in expedientes.csv
        with (out_dir / "expedientes.csv").open("r", encoding="utf-8", newline="") as fh:
            exp_rows = list(csv.DictReader(fh))
        quadrixam = [r for r in exp_rows if "quadrixam" in r["medicine_heading"].lower()]
        assert len(quadrixam) == 1
        assert quadrixam[0]["atc_level1"] == "C"
        assert quadrixam[0]["atc_level2"] == "C09"
        assert quadrixam[0]["atc_level3"] == "C09B"
        assert quadrixam[0]["atc_level4"] == "C09BX"
        assert quadrixam[0]["atc_level5"] == "C09BX06"

        # Verify tidy one-row-per-criterion format in expediente_criteria.csv
        with (out_dir / "expediente_criteria.csv").open("r", encoding="utf-8", newline="") as fh:
            crit_rows = list(csv.DictReader(fh))
        assert len(crit_rows) > 0
        for row in crit_rows:
            assert row["expediente_id"]
            assert row["session_number"]
            assert row["criterion_code"]
            assert "," not in row["criterion_code"]
            assert row["source"] in ("expediente", "presentation")


def test_export_parquet_integrity(cache_dir: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "export_parquet"
    manifest = _run_export("parquet", out_dir, cache_dir)

    assert manifest["format"] == "parquet"
    assert len(manifest["tables"]) == 5

    with CipmDatabase(cache_dir / "cipm.db") as db:
        for table_name in EXPORT_TABLES:
            pq_path = out_dir / f"{table_name}.parquet"
            assert pq_path.exists(), f"Missing exported file {pq_path}"

            table = pq.read_table(pq_path)
            _, db_rows = db.iter_table_rows(table_name)
            assert table.num_rows == len(db_rows)

        exp_table = pq.read_table(out_dir / "expedientes.parquet")
        for col in ("atc_level1", "atc_level2", "atc_level3", "atc_level4", "atc_level5"):
            assert col in exp_table.column_names

        crit_table = pq.read_table(out_dir / "expediente_criteria.parquet")
        assert crit_table.num_rows > 0
        assert set(crit_table.column_names) == {
            "id",
            "expediente_id",
            "session_number",
            "criterion_code",
            "source",
        }
