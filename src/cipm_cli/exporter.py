"""Relational dataset exporter (CSV and Parquet via PyArrow) for cipm-cli."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from cipm_cli import REGULATORY_NOTICE

if TYPE_CHECKING:
    from cipm_cli.db import CipmDatabase

EXPORT_TABLES: tuple[str, ...] = (
    "sessions",
    "expedientes",
    "presentations",
    "expediente_criteria",
    "audit_log",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _serialize_cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _write_csv(out_path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: _serialize_cell(row.get(col)) for col in columns})


def _rows_to_arrow_table(columns: list[str], rows: list[dict[str, Any]]) -> pa.Table:
    if not rows:
        schema = pa.schema([pa.field(col, pa.string()) for col in columns])
        return pa.Table.from_pydict({col: [] for col in columns}, schema=schema)

    arrays: list[pa.Array] = []
    fields: list[pa.Field] = []

    for col in columns:
        col_values = [_serialize_cell(row.get(col)) for row in rows]
        if all(val is None for val in col_values):
            arr = pa.array(col_values, type=pa.string())
        else:
            try:
                arr = pa.array(col_values)
            except (pa.ArrowInvalid, pa.ArrowTypeError):
                arr = pa.array(
                    [None if val is None else str(val) for val in col_values],
                    type=pa.string(),
                )
        arrays.append(arr)
        fields.append(pa.field(col, arr.type))

    return pa.Table.from_arrays(arrays, schema=pa.schema(fields))


def _write_parquet(out_path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    table = _rows_to_arrow_table(columns, rows)
    pq.write_table(table, out_path)


def export_dataset(
    db: CipmDatabase,
    out_dir: Path,
    fmt: Literal["csv", "parquet"],
) -> dict[str, Any]:
    """Export all 5 normalized CIPM relational tables to CSV or Parquet."""
    if fmt not in ("csv", "parquet"):
        raise ValueError(f"Unsupported export format: {fmt!r}. Expected 'csv' or 'parquet'.")

    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    table_entries: list[dict[str, Any]] = []

    for table_name in EXPORT_TABLES:
        columns, rows = db.iter_table_rows(table_name)
        out_path = out_dir / f"{table_name}.{fmt}"
        if fmt == "csv":
            _write_csv(out_path, columns, rows)
        else:
            _write_parquet(out_path, columns, rows)

        table_entries.append(
            {
                "table": table_name,
                "path": str(out_path),
                "rows": len(rows),
                "columns": columns,
                "sha256": _file_sha256(out_path),
            }
        )

    return {
        "format": fmt,
        "out_dir": str(out_dir),
        "tables": table_entries,
        "total_rows": sum(entry["rows"] for entry in table_entries),
        "exported_at": _utc_now_iso(),
        "notice": REGULATORY_NOTICE,
    }
