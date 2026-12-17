"""Normalized SQLite + FTS5 storage layer for cipm-cli."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cipm_cli.config import get_db_path
from cipm_cli.criteria import ATC_LEVEL1_GROUPS, CRITERIA_DEFINITIONS, lookup_criterion
from cipm_cli.models import ParsedSession

ALLOWED_EXPORT_TABLES = (
    "sessions",
    "expedientes",
    "presentations",
    "expediente_criteria",
    "audit_log",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_number INTEGER PRIMARY KEY,
    session_date TEXT,
    session_date_raw TEXT,
    title TEXT,
    source_url TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL,
    pdf_pages INTEGER NOT NULL,
    template_era TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    accepted_count INTEGER NOT NULL DEFAULT 0,
    denied_count INTEGER NOT NULL DEFAULT 0,
    expedientes_count INTEGER NOT NULL DEFAULT 0,
    presentations_count INTEGER NOT NULL DEFAULT 0,
    toc_items_count INTEGER NOT NULL DEFAULT 0,
    extraction_rate REAL
);

CREATE TABLE IF NOT EXISTS expedientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_number INTEGER NOT NULL REFERENCES sessions(session_number) ON DELETE CASCADE,
    session_date TEXT,
    expediente_index INTEGER NOT NULL,
    medicine_heading TEXT NOT NULL,
    decision TEXT NOT NULL,
    category TEXT NOT NULL,
    subcategory TEXT,
    active_ingredient TEXT,
    atc_code TEXT,
    atc_raw TEXT,
    atc_level1 TEXT,
    atc_level2 TEXT,
    atc_level3 TEXT,
    atc_level4 TEXT,
    atc_level5 TEXT,
    authorized_indication TEXT,
    financed_indication TEXT,
    target_indication TEXT,
    prescription_conditions TEXT,
    has_visado INTEGER,
    is_hospital_use INTEGER,
    is_hospital_dispensing INTEGER,
    has_seguimed INTEGER,
    resolution_text TEXT,
    criteria_codes_json TEXT NOT NULL DEFAULT '[]',
    source_url TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL,
    source_page INTEGER NOT NULL,
    parser_version TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    UNIQUE(session_number, expediente_index)
);

CREATE TABLE IF NOT EXISTS presentations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    expediente_id INTEGER NOT NULL REFERENCES expedientes(id) ON DELETE CASCADE,
    session_number INTEGER NOT NULL REFERENCES sessions(session_number) ON DELETE CASCADE,
    cn TEXT NOT NULL,
    laboratory TEXT,
    medicine_name TEXT NOT NULL,
    format_desc TEXT,
    pvl REAL,
    pvl_previous REAL,
    criteria_raw TEXT,
    criteria_codes_json TEXT NOT NULL DEFAULT '[]',
    source_page INTEGER
);

CREATE TABLE IF NOT EXISTS expediente_criteria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    expediente_id INTEGER NOT NULL REFERENCES expedientes(id) ON DELETE CASCADE,
    session_number INTEGER NOT NULL REFERENCES sessions(session_number) ON DELETE CASCADE,
    criterion_code TEXT NOT NULL,
    source TEXT NOT NULL,
    UNIQUE(expediente_id, criterion_code, source)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_number INTEGER NOT NULL,
    template_era TEXT NOT NULL,
    toc_detected INTEGER NOT NULL,
    toc_items_count INTEGER NOT NULL,
    extracted_expedientes_count INTEGER NOT NULL,
    extraction_rate REAL,
    toc_items_json TEXT NOT NULL,
    missing_from_body_json TEXT NOT NULL,
    extra_in_body_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL,
    source_url TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    extracted_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cima_cache (
    cn TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS expedientes_fts USING fts5(
    expediente_id UNINDEXED,
    medicine_heading,
    active_ingredient,
    atc_code,
    authorized_indication,
    financed_indication,
    resolution_text,
    laboratories,
    presentation_names,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE INDEX IF NOT EXISTS idx_expedientes_session ON expedientes(session_number);
CREATE INDEX IF NOT EXISTS idx_expedientes_atc ON expedientes(atc_code);
CREATE INDEX IF NOT EXISTS idx_expedientes_atc1 ON expedientes(atc_level1);
CREATE INDEX IF NOT EXISTS idx_expedientes_decision ON expedientes(decision);
CREATE INDEX IF NOT EXISTS idx_expedientes_category ON expedientes(category);
CREATE INDEX IF NOT EXISTS idx_presentations_cn ON presentations(cn);
CREATE INDEX IF NOT EXISTS idx_presentations_exp ON presentations(expediente_id);
CREATE INDEX IF NOT EXISTS idx_presentations_lab ON presentations(laboratory);
CREATE INDEX IF NOT EXISTS idx_criteria_code ON expediente_criteria(criterion_code);
CREATE INDEX IF NOT EXISTS idx_criteria_exp ON expediente_criteria(expediente_id);
CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_log(session_number);
"""


def _bool_to_int(val: bool | None) -> int | None:
    if val is None:
        return None
    return 1 if val else 0


def _int_to_bool(val: int | None) -> bool | None:
    if val is None:
        return None
    return bool(val)


def _build_fts_query(raw: str) -> str:
    """Build a safe FTS5 MATCH expression from free-text user input."""
    tokens = re.findall(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", raw)
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens)


def _normalize_criterion_filter(raw: str) -> str:
    """Normalize user criterion filter (e.g. 'a)' -> 'a', '96.2' -> 'Art. 96.2')."""
    info = lookup_criterion(raw)
    if info is not None:
        return info["code"]
    return raw.strip().rstrip(")").strip()


class CipmDatabase:
    """Normalized SQLite + FTS5 database for Spanish CIPM agreements."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> CipmDatabase:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Write / Sync Operations
    # ------------------------------------------------------------------

    def has_session(self, session_number: int, pdf_sha256: str | None = None) -> bool:
        """Return True if the session (and optionally exact PDF SHA-256) is already stored."""
        if pdf_sha256 is not None:
            row = self._conn.execute(
                "SELECT 1 FROM sessions WHERE session_number = ? AND pdf_sha256 = ?",
                (session_number, pdf_sha256),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT 1 FROM sessions WHERE session_number = ?",
                (session_number,),
            ).fetchone()
        return row is not None

    def upsert_parsed_session(self, parsed: ParsedSession) -> None:
        """Atomically replace a session and all its expedientes, presentations, criteria, and FTS index."""
        sess = parsed.session
        audit = parsed.audit

        with self._conn:
            # Remove previous FTS entries for this session before CASCADE delete
            self._conn.execute(
                """
                DELETE FROM expedientes_fts
                WHERE expediente_id IN (
                    SELECT id FROM expedientes WHERE session_number = ?
                )
                """,
                (sess.session_number,),
            )
            self._conn.execute(
                "DELETE FROM sessions WHERE session_number = ?",
                (sess.session_number,),
            )

            self._conn.execute(
                """
                INSERT INTO sessions (
                    session_number, session_date, session_date_raw, title,
                    source_url, pdf_sha256, pdf_pages, template_era,
                    parser_version, extracted_at, accepted_count, denied_count,
                    expedientes_count, presentations_count, toc_items_count, extraction_rate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sess.session_number,
                    sess.session_date,
                    sess.session_date_raw,
                    sess.title,
                    sess.source_url,
                    sess.pdf_sha256,
                    sess.pdf_pages,
                    sess.template_era,
                    sess.parser_version,
                    sess.extracted_at,
                    sess.accepted_count,
                    sess.denied_count,
                    sess.expedientes_count,
                    sess.presentations_count,
                    sess.toc_items_count,
                    sess.extraction_rate,
                ),
            )

            for exp in parsed.expedientes:
                cur = self._conn.execute(
                    """
                    INSERT INTO expedientes (
                        session_number, session_date, expediente_index, medicine_heading,
                        decision, category, subcategory, active_ingredient,
                        atc_code, atc_raw, atc_level1, atc_level2, atc_level3, atc_level4, atc_level5,
                        authorized_indication, financed_indication, target_indication,
                        prescription_conditions, has_visado, is_hospital_use,
                        is_hospital_dispensing, has_seguimed, resolution_text,
                        criteria_codes_json, source_url, pdf_sha256, source_page,
                        parser_version, extracted_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        exp.session_number,
                        exp.session_date,
                        exp.expediente_index,
                        exp.medicine_heading,
                        exp.decision,
                        exp.category,
                        exp.subcategory,
                        exp.active_ingredient,
                        exp.atc_code,
                        exp.atc_raw,
                        exp.atc_level1,
                        exp.atc_level2,
                        exp.atc_level3,
                        exp.atc_level4,
                        exp.atc_level5,
                        exp.authorized_indication,
                        exp.financed_indication,
                        exp.target_indication,
                        exp.prescription_conditions,
                        _bool_to_int(exp.has_visado),
                        _bool_to_int(exp.is_hospital_use),
                        _bool_to_int(exp.is_hospital_dispensing),
                        _bool_to_int(exp.has_seguimed),
                        exp.resolution_text,
                        json.dumps(exp.criteria_codes, ensure_ascii=False),
                        exp.source_url,
                        exp.pdf_sha256,
                        exp.source_page,
                        exp.parser_version,
                        exp.extracted_at,
                    ),
                )
                expediente_id = int(cur.lastrowid)

                pres_criteria_seen: set[str] = set()
                labs_seen: list[str] = []
                pres_names: list[str] = []

                for pres in exp.presentations:
                    self._conn.execute(
                        """
                        INSERT INTO presentations (
                            expediente_id, session_number, cn, laboratory,
                            medicine_name, format_desc, pvl, pvl_previous,
                            criteria_raw, criteria_codes_json, source_page
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            expediente_id,
                            exp.session_number,
                            pres.cn,
                            pres.laboratory,
                            pres.medicine_name,
                            pres.format_desc,
                            pres.pvl,
                            pres.pvl_previous,
                            pres.criteria_raw,
                            json.dumps(pres.criteria_codes, ensure_ascii=False),
                            pres.source_page,
                        ),
                    )
                    if pres.laboratory and pres.laboratory not in labs_seen:
                        labs_seen.append(pres.laboratory)
                    if pres.medicine_name:
                        pres_names.append(pres.medicine_name)
                    for code in pres.criteria_codes:
                        pres_criteria_seen.add(code)

                for code in pres_criteria_seen:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO expediente_criteria (
                            expediente_id, session_number, criterion_code, source
                        ) VALUES (?, ?, ?, 'presentation')
                        """,
                        (expediente_id, exp.session_number, code),
                    )

                for code in exp.criteria_codes:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO expediente_criteria (
                            expediente_id, session_number, criterion_code, source
                        ) VALUES (?, ?, ?, 'expediente')
                        """,
                        (expediente_id, exp.session_number, code),
                    )

                self._conn.execute(
                    """
                    INSERT INTO expedientes_fts (
                        expediente_id, medicine_heading, active_ingredient, atc_code,
                        authorized_indication, financed_indication, resolution_text,
                        laboratories, presentation_names
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        expediente_id,
                        exp.medicine_heading or "",
                        exp.active_ingredient or "",
                        exp.atc_code or "",
                        exp.authorized_indication or "",
                        exp.financed_indication or "",
                        exp.resolution_text or "",
                        " | ".join(labs_seen),
                        " | ".join(pres_names),
                    ),
                )

            self._conn.execute(
                """
                INSERT INTO audit_log (
                    session_number, template_era, toc_detected, toc_items_count,
                    extracted_expedientes_count, extraction_rate, toc_items_json,
                    missing_from_body_json, extra_in_body_json, warnings_json,
                    pdf_sha256, source_url, parser_version, extracted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit.session_number,
                    audit.template_era,
                    1 if audit.toc_detected else 0,
                    audit.toc_items_count,
                    audit.extracted_expedientes_count,
                    audit.extraction_rate,
                    json.dumps(audit.toc_items, ensure_ascii=False),
                    json.dumps(audit.missing_from_body, ensure_ascii=False),
                    json.dumps(audit.extra_in_body, ensure_ascii=False),
                    json.dumps(audit.warnings, ensure_ascii=False),
                    audit.pdf_sha256,
                    audit.source_url,
                    audit.parser_version,
                    audit.extracted_at,
                ),
            )

    # ------------------------------------------------------------------
    # Read / Query Operations
    # ------------------------------------------------------------------

    def _hydrate_expedientes(self, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
        """Convert raw expediente SQLite rows to dicts with nested presentations."""
        if not rows:
            return []

        exp_ids = [int(r["id"]) for r in rows]
        placeholders = ",".join("?" for _ in exp_ids)
        pres_rows = self._conn.execute(
            f"""
            SELECT * FROM presentations
            WHERE expediente_id IN ({placeholders})
            ORDER BY id ASC
            """,
            exp_ids,
        ).fetchall()

        pres_by_exp: dict[int, list[dict[str, Any]]] = {}
        for pr in pres_rows:
            p_dict = dict(pr)
            p_dict["criteria_codes"] = json.loads(p_dict.pop("criteria_codes_json", "[]"))
            pres_by_exp.setdefault(int(pr["expediente_id"]), []).append(p_dict)

        results: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            exp_id = int(d["id"])
            d["criteria_codes"] = json.loads(d.pop("criteria_codes_json", "[]"))
            d["has_visado"] = _int_to_bool(d.get("has_visado"))
            d["is_hospital_use"] = _int_to_bool(d.get("is_hospital_use"))
            d["is_hospital_dispensing"] = _int_to_bool(d.get("is_hospital_dispensing"))
            d["has_seguimed"] = _int_to_bool(d.get("has_seguimed"))
            d["presentations"] = pres_by_exp.get(exp_id, [])
            results.append(d)
        return results

    def list_sessions(self) -> list[dict[str, Any]]:
        """List all indexed CIPM sessions ordered newest first."""
        rows = self._conn.execute(
            "SELECT * FROM sessions ORDER BY session_number DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_session_detail(self, session_number: int) -> dict[str, Any] | None:
        """Return full session record, hydrated expedientes, and latest parsing audit."""
        sess_row = self._conn.execute(
            "SELECT * FROM sessions WHERE session_number = ?",
            (session_number,),
        ).fetchone()
        if sess_row is None:
            return None

        exp_rows = self._conn.execute(
            """
            SELECT * FROM expedientes
            WHERE session_number = ?
            ORDER BY expediente_index ASC
            """,
            (session_number,),
        ).fetchall()

        audit_row = self._conn.execute(
            """
            SELECT * FROM audit_log
            WHERE session_number = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (session_number,),
        ).fetchone()

        audit_dict: dict[str, Any] | None = None
        if audit_row is not None:
            audit_dict = dict(audit_row)
            audit_dict["toc_detected"] = bool(audit_dict["toc_detected"])
            audit_dict["toc_items"] = json.loads(audit_dict.pop("toc_items_json", "[]"))
            audit_dict["missing_from_body"] = json.loads(
                audit_dict.pop("missing_from_body_json", "[]")
            )
            audit_dict["extra_in_body"] = json.loads(
                audit_dict.pop("extra_in_body_json", "[]")
            )
            audit_dict["warnings"] = json.loads(audit_dict.pop("warnings_json", "[]"))

        return {
            "session": dict(sess_row),
            "expedientes": self._hydrate_expedientes(exp_rows),
            "audit": audit_dict,
        }

    def search(
        self,
        *,
        query: str | None = None,
        cn: str | None = None,
        atc: str | None = None,
        atc_level1: str | None = None,
        lab: str | None = None,
        decision: str | None = None,
        category: str | None = None,
        session: int | None = None,
        criteria: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Full-text and structured faceted search across CIPM expedientes."""
        joins: list[str] = []
        where: list[str] = []
        params: list[Any] = []
        order_by = "e.session_number DESC, e.expediente_index ASC"

        if query and query.strip():
            fts_q = _build_fts_query(query)
            if fts_q:
                joins.append("JOIN expedientes_fts fts ON fts.expediente_id = e.id")
                where.append("expedientes_fts MATCH ?")
                params.append(fts_q)
                order_by = "bm25(expedientes_fts), e.session_number DESC, e.expediente_index ASC"

        if cn and cn.strip():
            where.append(
                "EXISTS (SELECT 1 FROM presentations p WHERE p.expediente_id = e.id AND p.cn = ?)"
            )
            params.append(cn.strip())

        if atc and atc.strip():
            where.append("UPPER(e.atc_code) LIKE ?")
            params.append(f"{atc.strip().upper()}%")

        if atc_level1 and atc_level1.strip():
            where.append("UPPER(e.atc_level1) = ?")
            params.append(atc_level1.strip().upper()[:1])

        if lab and lab.strip():
            where.append(
                "EXISTS (SELECT 1 FROM presentations p WHERE p.expediente_id = e.id AND LOWER(COALESCE(p.laboratory, '')) LIKE ?)"
            )
            params.append(f"%{lab.strip().lower()}%")

        if decision and decision.strip():
            where.append("e.decision = ?")
            params.append(decision.strip().lower())

        if category and category.strip():
            where.append("e.category = ?")
            params.append(category.strip().lower())

        if session is not None:
            where.append("e.session_number = ?")
            params.append(int(session))

        if criteria and criteria.strip():
            norm_crit = _normalize_criterion_filter(criteria)
            where.append(
                "EXISTS (SELECT 1 FROM expediente_criteria ec WHERE ec.expediente_id = e.id AND LOWER(ec.criterion_code) = LOWER(?))"
            )
            params.append(norm_crit)

        sql = "SELECT e.* FROM expedientes e"
        if joins:
            sql += " " + " ".join(joins)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY {order_by} LIMIT ?"
        params.append(int(limit))

        rows = self._conn.execute(sql, params).fetchall()
        return self._hydrate_expedientes(rows)

    def get_history(self, term: str) -> list[dict[str, Any]]:
        """Return chronological regulatory timeline for a medicine, active ingredient, ATC, or 6-digit CN."""
        cleaned = term.strip()
        if not cleaned:
            return []

        if re.match(r"^\d{6}$", cleaned):
            rows = self._conn.execute(
                """
                SELECT e.* FROM expedientes e
                WHERE EXISTS (
                    SELECT 1 FROM presentations p
                    WHERE p.expediente_id = e.id AND p.cn = ?
                )
                ORDER BY e.session_number ASC, e.expediente_index ASC
                """,
                (cleaned,),
            ).fetchall()
            return self._hydrate_expedientes(rows)

        like_pat = f"%{cleaned.lower()}%"
        atc_pat = f"{cleaned.upper()}%"
        rows = self._conn.execute(
            """
            SELECT DISTINCT e.* FROM expedientes e
            LEFT JOIN presentations p ON p.expediente_id = e.id
            WHERE LOWER(e.medicine_heading) LIKE ?
               OR LOWER(COALESCE(e.active_ingredient, '')) LIKE ?
               OR UPPER(COALESCE(e.atc_code, '')) LIKE ?
               OR LOWER(COALESCE(p.medicine_name, '')) LIKE ?
            ORDER BY e.session_number ASC, e.expediente_index ASC
            """,
            (like_pat, like_pat, atc_pat, like_pat),
        ).fetchall()
        return self._hydrate_expedientes(rows)

    def get_stats(self, by: str | None = None) -> dict[str, Any]:
        """Compute aggregate statistics, optionally grouped by atc1, category, criteria, or session."""
        summary_row = self._conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM sessions) AS sessions_count,
                (SELECT COUNT(*) FROM expedientes) AS expedientes_count,
                (SELECT COUNT(*) FROM presentations) AS presentations_count,
                (SELECT COUNT(*) FROM expedientes WHERE decision = 'accepted') AS accepted_count,
                (SELECT COUNT(*) FROM expedientes WHERE decision = 'denied') AS denied_count
            """
        ).fetchone()
        assert summary_row is not None
        exp_total = int(summary_row["expedientes_count"])
        acc_total = int(summary_row["accepted_count"])

        result: dict[str, Any] = {
            "summary": {
                "sessions_count": int(summary_row["sessions_count"]),
                "expedientes_count": exp_total,
                "presentations_count": int(summary_row["presentations_count"]),
                "accepted_count": acc_total,
                "denied_count": int(summary_row["denied_count"]),
                "acceptance_rate": round(acc_total / exp_total, 4) if exp_total else None,
            }
        }

        if by is None:
            return result

        if by == "atc1":
            rows = self._conn.execute(
                """
                SELECT
                    COALESCE(atc_level1, 'UNKNOWN') AS group_key,
                    COUNT(*) AS total,
                    SUM(CASE WHEN decision = 'accepted' THEN 1 ELSE 0 END) AS accepted,
                    SUM(CASE WHEN decision = 'denied' THEN 1 ELSE 0 END) AS denied
                FROM expedientes
                GROUP BY group_key
                ORDER BY total DESC, group_key ASC
                """
            ).fetchall()
            result["by"] = "atc1"
            result["breakdown"] = [
                {
                    "atc_level1": r["group_key"],
                    "label": ATC_LEVEL1_GROUPS.get(r["group_key"], "Desconocido / Sin ATC"),
                    "total": int(r["total"]),
                    "accepted": int(r["accepted"]),
                    "denied": int(r["denied"]),
                    "acceptance_rate": round(int(r["accepted"]) / int(r["total"]), 4)
                    if int(r["total"])
                    else None,
                }
                for r in rows
            ]
        elif by == "category":
            rows = self._conn.execute(
                """
                SELECT
                    category,
                    COUNT(*) AS total,
                    SUM(CASE WHEN decision = 'accepted' THEN 1 ELSE 0 END) AS accepted,
                    SUM(CASE WHEN decision = 'denied' THEN 1 ELSE 0 END) AS denied
                FROM expedientes
                GROUP BY category
                ORDER BY total DESC, category ASC
                """
            ).fetchall()
            result["by"] = "category"
            result["breakdown"] = [
                {
                    "category": r["category"],
                    "total": int(r["total"]),
                    "accepted": int(r["accepted"]),
                    "denied": int(r["denied"]),
                    "acceptance_rate": round(int(r["accepted"]) / int(r["total"]), 4)
                    if int(r["total"])
                    else None,
                }
                for r in rows
            ]
        elif by == "criteria":
            rows = self._conn.execute(
                """
                SELECT
                    ec.criterion_code,
                    COUNT(DISTINCT ec.expediente_id) AS total,
                    COUNT(DISTINCT CASE WHEN e.decision = 'accepted' THEN ec.expediente_id END) AS accepted,
                    COUNT(DISTINCT CASE WHEN e.decision = 'denied' THEN ec.expediente_id END) AS denied
                FROM expediente_criteria ec
                JOIN expedientes e ON e.id = ec.expediente_id
                GROUP BY ec.criterion_code
                ORDER BY total DESC, ec.criterion_code ASC
                """
            ).fetchall()
            result["by"] = "criteria"
            result["breakdown"] = [
                {
                    "criterion_code": r["criterion_code"],
                    "short_label": CRITERIA_DEFINITIONS.get(r["criterion_code"], {}).get(
                        "short_label"
                    ),
                    "total": int(r["total"]),
                    "accepted": int(r["accepted"]),
                    "denied": int(r["denied"]),
                    "acceptance_rate": round(int(r["accepted"]) / int(r["total"]), 4)
                    if int(r["total"])
                    else None,
                }
                for r in rows
            ]
        elif by == "session":
            rows = self._conn.execute(
                """
                SELECT
                    session_number, session_date, template_era,
                    expedientes_count, accepted_count, denied_count,
                    presentations_count, toc_items_count, extraction_rate
                FROM sessions
                ORDER BY session_number DESC
                """
            ).fetchall()
            result["by"] = "session"
            result["breakdown"] = [dict(r) for r in rows]
        else:
            raise ValueError(
                f"Unsupported stats grouping '{by}'. Expected one of: atc1, category, criteria, session."
            )

        return result

    # ------------------------------------------------------------------
    # CIMA Cache
    # ------------------------------------------------------------------

    def get_cima_cache(self, cn: str) -> dict[str, Any] | None:
        """Retrieve cached CIMA payload for a 6-digit CN, or None if not cached."""
        row = self._conn.execute(
            "SELECT payload_json, fetched_at FROM cima_cache WHERE cn = ?",
            (cn.strip(),),
        ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload_json"])
        if isinstance(payload, dict) and "fetched_at" not in payload:
            payload["fetched_at"] = row["fetched_at"]
        return payload

    def put_cima_cache(self, cn: str, payload: dict[str, Any]) -> None:
        """Store or update CIMA payload in SQLite cache."""
        fetched_at = payload.get("fetched_at") or datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO cima_cache (cn, payload_json, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cn) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at
                """,
                (cn.strip(), json.dumps(payload, ensure_ascii=False), fetched_at),
            )

    # ------------------------------------------------------------------
    # Export Helper
    # ------------------------------------------------------------------

    def iter_table_rows(self, table_name: str) -> tuple[list[str], list[dict[str, Any]]]:
        """Return (column_names, rows_as_dicts) for an allowed export table."""
        if table_name not in ALLOWED_EXPORT_TABLES:
            raise ValueError(
                f"Table '{table_name}' is not exportable. Allowed: {', '.join(ALLOWED_EXPORT_TABLES)}"
            )
        cur = self._conn.execute(f"SELECT * FROM {table_name}")
        columns = [desc[0] for desc in cur.description] if cur.description else []
        rows = [dict(r) for r in cur.fetchall()]
        return columns, rows
