"""Agent-first JSON CLI entrypoint for cipm-cli."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal, Optional

import click
import typer

from cipm_cli import PARSER_VERSION, REGULATORY_NOTICE, __version__
from cipm_cli.cima import fetch_cima_by_cn
from cipm_cli.config import get_db_path, get_pdfs_dir
from cipm_cli.criteria import CRITERIA_DEFINITIONS, lookup_criterion
from cipm_cli.db import CipmDatabase
from cipm_cli.exporter import export_dataset
from cipm_cli.http_client import BlockedError, HttpClientError, PoliteHttpClient
from cipm_cli.models import CimaInfo, get_json_schemas
from cipm_cli.output import EXIT_DOMAIN, EXIT_ERROR, EXIT_OK, emit_error, emit_json, emit_log
from cipm_cli.parser import compute_sha256, parse_pdf
from cipm_cli.scraper import discover_sessions

VALID_DECISIONS = frozenset({"accepted", "denied"})
VALID_CATEGORIES = frozenset(
    {"new_medicine", "new_indication", "offer_alteration", "allegations", "unknown"}
)
VALID_STATS_BY = frozenset({"atc1", "category", "criteria", "session"})
VALID_EXPORT_FORMATS = frozenset({"csv", "parquet"})

app = typer.Typer(
    name="cipm",
    help="Agent-first JSON CLI and reproducible ETL for Spanish CIPM agreements.",
    pretty_exceptions_enable=False,
    rich_markup_mode=None,
    add_completion=False,
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        emit_json(
            {
                "version": __version__,
                "parser_version": PARSER_VERSION,
                "notice": REGULATORY_NOTICE,
            },
            include_notice=False,
        )
        raise typer.Exit(code=EXIT_OK)


@app.callback()
def _root_callback(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show CLI and parser version as JSON and exit.",
    ),
) -> None:
    """cipm-cli root command."""


@app.command("sync")
def sync_cmd(
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        min=1,
        help="Maximum number of valid sessions (newest first) to process.",
    ),
    from_session: Optional[int] = typer.Option(
        None,
        "--from-session",
        min=1,
        help="Only process sessions with session_number >= NUM.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Re-download and re-parse sessions even if already cached.",
    ),
) -> None:
    """Discover, download, parse, and cache CIPM session PDFs into SQLite."""
    pdfs_dir = get_pdfs_dir()
    skipped_broken: list[dict[str, Any]] = []
    skipped_cached = 0
    synced: list[dict[str, Any]] = []
    parsing_audit: list[dict[str, Any]] = []

    with PoliteHttpClient() as client, CipmDatabase() as db:
        emit_log("discover_start")
        discovered = discover_sessions(client)
        emit_log("discover_complete", discovered_count=len(discovered))

        if from_session is not None:
            discovered = [s for s in discovered if s.session_number >= from_session]

        valid_links = []
        for link in discovered:
            if link.is_broken_link:
                emit_log(
                    "session_skipped_broken",
                    session_number=link.session_number,
                    url=link.url,
                    warning=link.warning,
                )
                skipped_broken.append(link.model_dump(mode="json"))
            else:
                valid_links.append(link)

        if limit is not None:
            valid_links = valid_links[:limit]

        for link in valid_links:
            if not force and db.has_session(link.session_number):
                emit_log("session_skipped_cached", session_number=link.session_number)
                skipped_cached += 1
                continue

            dest_path = pdfs_dir / f"cipm_{link.session_number}.pdf"
            emit_log("session_download_start", session_number=link.session_number, url=link.url)
            client.download_file(link.url, dest_path)

            pdf_sha256 = compute_sha256(dest_path)
            if not force and db.has_session(link.session_number, pdf_sha256=pdf_sha256):
                emit_log(
                    "session_skipped_unchanged",
                    session_number=link.session_number,
                    pdf_sha256=pdf_sha256,
                )
                skipped_cached += 1
                continue

            emit_log("session_parse_start", session_number=link.session_number, path=str(dest_path))
            parsed = parse_pdf(
                dest_path,
                source_url=link.url,
                session_number_hint=link.session_number,
            )
            db.upsert_parsed_session(parsed)

            emit_log(
                "session_synced",
                session_number=parsed.session.session_number,
                expedientes_count=parsed.session.expedientes_count,
                presentations_count=parsed.session.presentations_count,
                extraction_rate=parsed.session.extraction_rate,
            )
            synced.append(parsed.session.model_dump(mode="json"))
            parsing_audit.append(parsed.audit.model_dump(mode="json"))

    emit_json(
        {
            "synced_count": len(synced),
            "skipped_cached": skipped_cached,
            "skipped_broken_count": len(skipped_broken),
            "skipped_broken": skipped_broken,
            "synced": synced,
            "parsing_audit": parsing_audit,
            "db_path": str(get_db_path()),
        }
    )


@app.command("sessions")
def sessions_cmd() -> None:
    """List all locally cached CIPM sessions."""
    with CipmDatabase() as db:
        rows = db.list_sessions()

    if not rows:
        emit_error(
            "No CIPM sessions cached locally. Run `cipm sync` first.",
            code="NO_RESULTS",
            exit_code=EXIT_DOMAIN,
        )

    emit_json({"count": len(rows), "sessions": rows})


@app.command("session")
def session_cmd(
    session_number: int = typer.Argument(..., help="CIPM session number (e.g. 275)."),
) -> None:
    """Return full details for a single cached CIPM session."""
    with CipmDatabase() as db:
        detail = db.get_session_detail(session_number)

    if detail is None:
        emit_error(
            f"CIPM session {session_number} not found in local cache.",
            code="NOT_FOUND",
            exit_code=EXIT_DOMAIN,
        )

    emit_json(detail)


def _enrich_results_with_cima(results: list[dict[str, Any]], db: CipmDatabase) -> None:
    seen: dict[str, CimaInfo] = {}
    with PoliteHttpClient() as client:
        for item in results:
            presentations = item.get("presentations")
            if isinstance(presentations, list):
                for pres in presentations:
                    if not isinstance(pres, dict):
                        continue
                    pres_cn = pres.get("cn")
                    if isinstance(pres_cn, str) and pres_cn.strip():
                        key = pres_cn.strip()
                        if key not in seen:
                            seen[key] = fetch_cima_by_cn(key, client, db=db)
                        pres["cima"] = seen[key].model_dump(mode="json")
            elif isinstance(item.get("cn"), str) and item["cn"].strip():
                key = item["cn"].strip()
                if key not in seen:
                    seen[key] = fetch_cima_by_cn(key, client, db=db)
                item["cima"] = seen[key].model_dump(mode="json")


@app.command("search")
def search_cmd(
    query: Optional[str] = typer.Argument(None, help="Full-text search query (FTS5)."),
    cn: Optional[str] = typer.Option(None, "--cn", help="6-digit Código Nacional."),
    atc: Optional[str] = typer.Option(None, "--atc", help="ATC code or prefix (e.g. L01FF01, L01)."),
    atc_level1: Optional[str] = typer.Option(None, "--atc-level1", help="WHO ATC Level 1 letter."),
    lab: Optional[str] = typer.Option(None, "--lab", help="Laboratory name filter."),
    decision: Optional[str] = typer.Option(
        None,
        "--decision",
        help="Decision filter: accepted or denied.",
    ),
    category: Optional[str] = typer.Option(
        None,
        "--category",
        help="Category filter: new_medicine, new_indication, offer_alteration, allegations, unknown.",
    ),
    session: Optional[int] = typer.Option(None, "--session", help="Filter by CIPM session number."),
    criteria: Optional[str] = typer.Option(
        None,
        "--criteria",
        help="Filter by RDL 1/2015 criterion code (e.g. c, d, Art. 96.2).",
    ),
    with_cima: bool = typer.Option(
        False,
        "--with-cima",
        help="Enrich matched presentations with AEMPS CIMA metadata.",
    ),
    limit: int = typer.Option(50, "--limit", min=1, help="Maximum number of results to return."),
    jsonl: bool = typer.Option(False, "--jsonl", help="Emit newline-delimited JSON records."),
) -> None:
    """Search CIPM agreements using full-text search and structured filters."""
    normalized_decision = decision.strip().lower() if decision else None
    if normalized_decision is not None and normalized_decision not in VALID_DECISIONS:
        emit_error(
            f"Invalid --decision '{decision}'. Expected one of: accepted, denied.",
            code="INVALID_FILTER",
            exit_code=EXIT_DOMAIN,
        )

    normalized_category = category.strip().lower() if category else None
    if normalized_category is not None and normalized_category not in VALID_CATEGORIES:
        emit_error(
            f"Invalid --category '{category}'. Expected one of: {', '.join(sorted(VALID_CATEGORIES))}.",
            code="INVALID_FILTER",
            exit_code=EXIT_DOMAIN,
        )

    normalized_atc1 = atc_level1.strip().upper() if atc_level1 else None

    with CipmDatabase() as db:
        results = db.search(
            query=query,
            cn=cn,
            atc=atc,
            atc_level1=normalized_atc1,
            lab=lab,
            decision=normalized_decision,
            category=normalized_category,
            session=session,
            criteria=criteria,
            limit=limit,
        )
        if not results:
            emit_error(
                "No matching CIPM records found.",
                code="NO_RESULTS",
                exit_code=EXIT_DOMAIN,
            )

        if with_cima:
            _enrich_results_with_cima(results, db)

    if jsonl:
        emit_json(results, include_notice=False, jsonl=True)
    else:
        emit_json({"count": len(results), "results": results})


@app.command("history")
def history_cmd(
    term: str = typer.Argument(..., help="Medicine name, active ingredient, ATC, or CN."),
) -> None:
    """Show chronological CIPM evaluation trajectory for a medicine or active ingredient."""
    with CipmDatabase() as db:
        rows = db.get_history(term)

    if not rows:
        emit_error(
            f"No historical CIPM records found for '{term}'.",
            code="NO_RESULTS",
            exit_code=EXIT_DOMAIN,
        )

    emit_json({"query": term, "count": len(rows), "history": rows})


@app.command("stats")
def stats_cmd(
    by: Optional[str] = typer.Option(
        None,
        "--by",
        help="Optional aggregation dimension: atc1, category, criteria, or session.",
    ),
) -> None:
    """Compute descriptive statistics across locally cached CIPM sessions."""
    normalized_by = by.strip().lower() if by else None
    if normalized_by is not None and normalized_by not in VALID_STATS_BY:
        emit_error(
            f"Invalid --by '{by}'. Expected one of: atc1, category, criteria, session.",
            code="INVALID_GROUP_BY",
            exit_code=EXIT_DOMAIN,
        )

    with CipmDatabase() as db:
        stats = db.get_stats(by=normalized_by)

    emit_json(stats)


@app.command("export")
def export_cmd(
    fmt: str = typer.Option(
        ...,
        "--format",
        "-f",
        help="Output dataset format: csv or parquet.",
    ),
    out: Path = typer.Option(
        ...,
        "--out",
        "-o",
        help="Target output directory for normalized relational tables.",
    ),
) -> None:
    """Export all 5 normalized CIPM tables to CSV or Parquet."""
    normalized_fmt = fmt.strip().lower()
    if normalized_fmt not in VALID_EXPORT_FORMATS:
        emit_error(
            f"Invalid --format '{fmt}'. Expected 'csv' or 'parquet'.",
            code="INVALID_FORMAT",
            exit_code=EXIT_DOMAIN,
        )

    export_fmt: Literal["csv", "parquet"] = "csv" if normalized_fmt == "csv" else "parquet"
    with CipmDatabase() as db:
        manifest = export_dataset(db, out, export_fmt)

    emit_json(manifest)


@app.command("criteria")
def criteria_cmd(
    code: Optional[str] = typer.Argument(
        None,
        help="Optional RDL 1/2015 criterion letter or article (e.g. c, d, Art. 96.2).",
    ),
) -> None:
    """Return official RDL 1/2015 legal criteria definitions."""
    if code is None:
        emit_json(
            {
                "count": len(CRITERIA_DEFINITIONS),
                "criteria": list(CRITERIA_DEFINITIONS.values()),
            }
        )
        return

    found = lookup_criterion(code)
    if found is None:
        emit_error(
            f"Unknown RDL 1/2015 legal criterion: '{code}'.",
            code="NOT_FOUND",
            exit_code=EXIT_DOMAIN,
        )

    emit_json(dict(found))


@app.command("schema")
def schema_cmd() -> None:
    """Emit JSON Schemas for all public cipm-cli data models."""
    emit_json(get_json_schemas(), include_notice=False)


def main() -> None:
    """CLI entrypoint ensuring strict JSON errors on stderr and POSIX exit codes."""
    try:
        app(standalone_mode=False)
    except typer.Exit as exc:
        sys.exit(exc.exit_code)
    except click.exceptions.Exit as exc:
        sys.exit(exc.exit_code)
    except click.UsageError as exc:
        emit_error(exc.format_message(), code="USAGE_ERROR", exit_code=EXIT_ERROR)
    except click.ClickException as exc:
        emit_error(exc.format_message(), code="CLI_ERROR", exit_code=EXIT_ERROR)
    except BlockedError as exc:
        emit_error(exc.message, code=exc.code, retries=exc.retries, exit_code=EXIT_ERROR)
    except HttpClientError as exc:
        emit_error(exc.message, code=exc.code, retries=exc.retries, exit_code=EXIT_ERROR)
    except KeyboardInterrupt:
        emit_error("Interrupted by user.", code="INTERRUPTED", exit_code=EXIT_ERROR)
    except Exception as exc:
        emit_error(str(exc), code="INTERNAL_ERROR", exit_code=EXIT_ERROR)


if __name__ == "__main__":
    main()
