"""Build static web data bundle (JSON + downloadable CSVs) from the local CIPM SQLite DB."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from cipm_cli import PARSER_VERSION, REGULATORY_NOTICE, __version__
from cipm_cli.criteria import ATC_LEVEL1_GROUPS, CRITERIA_DEFINITIONS
from cipm_cli.db import CipmDatabase
from cipm_cli.exporter import export_dataset


def build_web_data(out_dir: Path, db_path: Path | None = None) -> dict:
    data_dir = out_dir / "data"
    csv_dir = data_dir / "csv"
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_dir.mkdir(parents=True, exist_ok=True)

    with CipmDatabase(db_path=db_path) as db:
        sessions = db.list_sessions()
        stats_overall = db.get_stats()
        stats_atc1 = db.get_stats(by="atc1")
        stats_category = db.get_stats(by="category")
        stats_criteria = db.get_stats(by="criteria")
        stats_session = db.get_stats(by="session")

        # Export downloadable CSVs
        csv_manifest = export_dataset(db, csv_dir, fmt="csv")

        # Load all expedientes with presentations & criteria
        all_expedientes: list[dict] = []
        audit_rows: list[dict] = []

        for s in sessions:
            detail = db.get_session_detail(s["session_number"])
            if not detail:
                continue
            if detail.get("audit"):
                audit_rows.append(detail["audit"])
            for exp in detail.get("expedientes", []):
                presentations = exp.get("presentations", [])
                pvls = [p["pvl"] for p in presentations if p.get("pvl") is not None]
                labs = sorted(
                    {p["laboratory"] for p in presentations if p.get("laboratory")}
                )
                all_expedientes.append(
                    {
                        "id": exp["id"],
                        "session_number": exp["session_number"],
                        "session_date": exp.get("session_date"),
                        "expediente_index": exp["expediente_index"],
                        "medicine_heading": exp["medicine_heading"],
                        "decision": exp["decision"],
                        "category": exp["category"],
                        "subcategory": exp.get("subcategory"),
                        "active_ingredient": exp.get("active_ingredient"),
                        "atc_code": exp.get("atc_code"),
                        "atc_level1": exp.get("atc_level1"),
                        "atc_level2": exp.get("atc_level2"),
                        "atc_level3": exp.get("atc_level3"),
                        "authorized_indication": exp.get("authorized_indication"),
                        "financed_indication": exp.get("financed_indication"),
                        "target_indication": exp.get("target_indication"),
                        "prescription_conditions": exp.get("prescription_conditions"),
                        "has_visado": exp.get("has_visado"),
                        "is_hospital_use": exp.get("is_hospital_use"),
                        "is_hospital_dispensing": exp.get("is_hospital_dispensing"),
                        "has_seguimed": exp.get("has_seguimed"),
                        "resolution_text": exp.get("resolution_text"),
                        "criteria_codes": exp.get("criteria_codes", []),
                        "laboratories": labs,
                        "pvl_min": min(pvls) if pvls else None,
                        "pvl_max": max(pvls) if pvls else None,
                        "presentations_count": len(presentations),
                        "presentations": [
                            {
                                "cn": p["cn"],
                                "laboratory": p.get("laboratory"),
                                "medicine_name": p["medicine_name"],
                                "format_desc": p.get("format_desc"),
                                "pvl": p.get("pvl"),
                                "pvl_previous": p.get("pvl_previous"),
                                "criteria_raw": p.get("criteria_raw"),
                                "source_page": p.get("source_page"),
                            }
                            for p in presentations
                        ],
                        "source_url": exp["source_url"],
                        "pdf_sha256": exp["pdf_sha256"],
                        "source_page": exp["source_page"],
                    }
                )

        # Find interesting multi-session medicines for longitudinal quick examples
        by_med: dict[str, list[dict]] = {}
        for exp in all_expedientes:
            key = (exp["medicine_heading"] or "").replace("®", "").strip()
            if not key:
                continue
            by_med.setdefault(key, []).append(exp)

        multi_session_examples: list[dict] = []
        for med, items in by_med.items():
            uniq_sessions = sorted({i["session_number"] for i in items})
            if len(uniq_sessions) >= 2:
                decisions = {i["decision"] for i in items}
                has_both = "accepted" in decisions and "denied" in decisions
                multi_session_examples.append(
                    {
                        "name": med,
                        "sessions_count": len(uniq_sessions),
                        "has_decision_change": has_both,
                    }
                )
        multi_session_examples.sort(
            key=lambda x: (not x["has_decision_change"], -x["sessions_count"], x["name"])
        )

        # Compute criteria breakdown by decision (accepted vs denied)
        crit_by_decision: dict[str, dict[str, int]] = {}
        for exp in all_expedientes:
            dec = exp["decision"]
            for code in set(exp.get("criteria_codes", [])):
                bucket = crit_by_decision.setdefault(code, {"accepted": 0, "denied": 0})
                bucket[dec] = bucket.get(dec, 0) + 1

        crit_breakdown = [
            {
                "code": code,
                "accepted": counts["accepted"],
                "denied": counts["denied"],
                "total": counts["accepted"] + counts["denied"],
                "label": CRITERIA_DEFINITIONS.get(code, {}).get("short_label", code),
            }
            for code, counts in crit_by_decision.items()
        ]
        crit_breakdown.sort(key=lambda x: -x["total"])

        # Overall TOC extraction rate for Era 2 sessions
        toc_total = sum(s.get("toc_items_count") or 0 for s in sessions if s.get("toc_items_count"))
        extracted_with_toc = sum(
            s.get("expedientes_count") or 0 for s in sessions if s.get("toc_items_count")
        )
        overall_extraction_rate = (
            round(extracted_with_toc / toc_total, 4) if toc_total > 0 else None
        )

        summary = stats_overall.get("summary", {})
        payload = {
            "meta": {
                "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "cli_version": __version__,
                "parser_version": PARSER_VERSION,
                "notice": REGULATORY_NOTICE,
                "sessions_count": len(sessions),
                "expedientes_count": len(all_expedientes),
                "presentations_count": summary.get("presentations_count", 0),
                "accepted_count": summary.get("accepted_count", 0),
                "denied_count": summary.get("denied_count", 0),
                "acceptance_rate": summary.get("acceptance_rate"),
                "overall_extraction_rate": overall_extraction_rate,
                "date_min": min(
                    (s["session_date"] for s in sessions if s.get("session_date")), default=None
                ),
                "date_max": max(
                    (s["session_date"] for s in sessions if s.get("session_date")), default=None
                ),
            },
            "sessions": sessions,
            "audit": audit_rows,
            "stats": {
                "overall": summary,
                "by_atc1": stats_atc1.get("breakdown", []),
                "by_category": stats_category.get("breakdown", []),
                "by_criteria": crit_breakdown,
                "by_session": stats_session.get("breakdown", []),
            },
            "criteria_defs": CRITERIA_DEFINITIONS,
            "atc1_names": ATC_LEVEL1_GROUPS,
            "longitudinal_examples": multi_session_examples[:10],
            "csv_files": [
                {
                    "table": info["table"],
                    "filename": f"{info['table']}.csv",
                    "rows": info["rows"],
                    "sha256": info["sha256"],
                }
                for info in csv_manifest["tables"]
            ],
            "expedientes": all_expedientes,
        }

    out_json = data_dir / "cipm_data.json"
    out_json.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return {
        "json_path": str(out_json),
        "json_size_kb": round(out_json.stat().st_size / 1024, 1),
        "sessions": len(sessions),
        "expedientes": len(all_expedientes),
        "longitudinal_examples": [x["name"] for x in multi_session_examples[:6]],
    }


if __name__ == "__main__":
    result = build_web_data(Path("site"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
