---
name: cipm-cli
description: >-
  Query, audit, and export Spain's CIPM (Comisión Interministerial de Precios
  de los Medicamentos) pharmaceutical pricing and reimbursement agreements via
  a deterministic JSON-first CLI with optional AEMPS CIMA enrichment.
---

# cipm-cli Agent Skill

Use `cipm` (or `uv run cipm`) to query official Spanish pharmaceutical pricing and reimbursement decisions (CIPM *Acuerdos*, Ministry of Health, 2018–present), inspect RDL 1/2015 legal criteria, enrich presentations with AEMPS CIMA metadata, and export normalized CSV/Parquet datasets.

## Output & Error Contract

- **`stdout`**: Strictly valid UTF-8 JSON (or NDJSON with `--jsonl`), **zero ANSI escape codes**.
- **`stderr`**: Structured JSON logs during `sync`, or a single JSON error object on failure:
  ```json
  {"error": "...", "code": "...", "retries": []}
  ```
- **Exit codes**:
  - `0`: Success.
  - `1`: Domain / query error (`NO_RESULTS`, `NOT_FOUND`, `INVALID_FILTER`, `INVALID_FORMAT`, `INVALID_GROUP_BY`).
  - `2`: Usage error (`USAGE_ERROR`), HTTP/network error, or internal error.
- **Regulatory caveat**: Every JSON response includes `notice` noting that CIPM agreements are provisional proposals subject to allegations until formal DGCYF resolution and Nomenclátor inclusion. Always preserve this caveat when summarizing decisions.
- **Cache override**: Set `CIPM_CACHE_DIR=/path/to/dir` for isolated or reproducible runs (default: `~/.cache/cipm-cli`).

## Workflow

1. **Check local cache first** (avoid unnecessary network traffic):
   ```bash
   cipm sessions
   ```
   If exit code is `1` (`NO_RESULTS`), populate the cache politely (`>= 1 req/s` built-in):
   ```bash
   cipm sync --limit 3
   ```
   Or sync a specific range:
   ```bash
   cipm sync --from-session 250
   ```

2. **Inspect schemas if you need exact field names**:
   ```bash
   cipm schema
   ```

3. **Run targeted queries**:
   - **Full session detail + TOC audit**:
     ```bash
     cipm session 275
     ```
   - **Faceted & FTS5 search** (combine any flags):
     ```bash
     cipm search [QUERY] \
       [--cn 706934] \
       [--atc L01FF] \
       [--atc-level1 L] \
       [--lab SERVIER] \
       [--decision accepted|denied] \
       [--category new_medicine|new_indication|offer_alteration|allegations] \
       [--session 275] \
       [--criteria a|b|c|d|e|f|92.2|93|96|96.2|98] \
       [--with-cima] \
       [--limit 50] \
       [--jsonl]
     ```
   - **Longitudinal drug trajectory across sessions** (accepts brand name, active ingredient, ATC prefix, or 6-digit CN):
     ```bash
     cipm history Opdivo
     cipm history 706934
     ```
   - **Descriptive statistics**:
     ```bash
     cipm stats
     cipm stats --by atc1       # WHO ATC Level 1 breakdown
     cipm stats --by category   # new_medicine, new_indication, offer_alteration, allegations
     cipm stats --by criteria   # RDL 1/2015 criteria frequencies
     cipm stats --by session    # Per-session counts & TOC extraction_rate
     ```
   - **RDL 1/2015 legal criteria lookup**:
     ```bash
     cipm criteria        # All criteria definitions
     cipm criteria d      # Budgetary impact (Art. 92.1.d)
     cipm criteria 96.2   # Price revision (Art. 96.2)
     ```
   - **Relational dataset export** (writes `sessions`, `expedientes`, `presentations`, `expediente_criteria`, `audit_log`):
     ```bash
     cipm export --format parquet --out ./cipm_parquet
     cipm export --format csv --out ./cipm_csv
     ```

## Best Practices for Agents

- Prefer `cipm search --jsonl` when iterating over large result sets.
- Only pass `--with-cima` on narrowed searches (e.g. `--cn` or small `--limit`), because uncached CNs trigger polite rate-limited calls to `cima.aemps.es` (`>= 1 req/s`).
- Always check `audit.extraction_rate` when reporting completeness for Era 2 sessions (`1.0` = 100% TOC-to-body parity).
- Never scrape `sanidad.gob.es` directly when `cipm sync` already handles broken links, retries, SHA-256 deduplication, and politeness throttling.
