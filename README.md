# cipm-cli

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Agent-first JSON CLI and reproducible ETL pipeline for Spain's CIPM (*Comisión Interministerial de Precios de los Medicamentos*) pricing and reimbursement agreements.**

`cipm-cli` scrapes, downloads, parses, audits, and normalizes official CIPM agreement PDFs published by the Spanish Ministry of Health (*Ministerio de Sanidad*, 2018–present, spanning both Legacy Era 1 and Modern Era 2 templates) into a local SQLite + FTS5 database, with optional live enrichment from the **AEMPS CIMA REST API** and one-command relational dataset exports to **CSV** and **Parquet**.

It is engineered for two complementary workflows:

1. **Agent-First JSON CLI**: Deterministic, machine-parseable `stdout` (zero ANSI escape codes), structured JSON `stderr` logs/errors, POSIX exit codes (`0`/`1`/`2`), `--jsonl` streaming, and `cipm schema` JSON Schema introspection for AI agents, LLMs, and shell pipelines (`jq`).
2. **Reproducible Health Economics ETL**: Publication-grade data provenance (`source_url`, `pdf_sha256`, `source_page`, `parser_version`, `extracted_at`), automated TOC-vs-body completeness auditing (`parsing_audit`), WHO ATC Level 1–5 decomposition, and tidy relational CSV/Parquet exports designed for health economics and pharmaceutical policy research (e.g., *Gaceta Sanitaria*).

---

## Regulatory Notice

> *Los acuerdos de la Comisión Interministerial de Precios de los Medicamentos (CIPM) son propuestas provisionales sujetas a trámite de alegaciones y no constituyen resolución definitiva hasta la Resolución expresa de la Dirección General de Cartera Común de Servicios del Sistema Nacional de Salud y Farmacia (DGCYF) y su incorporación al Nomenclátor oficial de facturación.*

This mandatory regulatory notice is automatically embedded in the `notice` field of all JSON command responses and export manifests.

---

## Installation

`cipm-cli` requires **Python 3.12+** and is designed for [`uv`](https://docs.astral.sh/uv/).

```bash
# Install globally as a CLI tool with uv
uv tool install .

# Or run directly without permanent installation
uvx --from . cipm --version

# Development installation in a local virtual environment
uv sync
uv run cipm --version
```

### Cache & Database Configuration

All downloaded PDFs, the SQLite + FTS5 database (`cipm.db`), and the CIMA API cache live in a single cache directory resolved in the following precedence order:

1. `$CIPM_CACHE_DIR` (explicit override, ideal for reproducible studies or CI)
2. `$XDG_CACHE_HOME/cipm-cli`
3. `~/.cache/cipm-cli` (default)

```text
<cache_dir>/
├── cipm.db          # Normalized SQLite + FTS5 database + CIMA cache
└── pdfs/
    ├── cipm_275.pdf
    └── ...
```

---

## CLI Reference

`cipm-cli` exposes **9 subcommands** plus `--version`. Every command emits strictly valid UTF-8 JSON to `stdout`.

| Command | Purpose |
|---|---|
| `cipm --version` | Emit CLI version, `parser_version`, and regulatory notice |
| `cipm sync` | Discover, download, parse, audit, and cache CIPM session PDFs |
| `cipm sessions` | List all locally cached CIPM sessions (newest first) |
| `cipm session <NUM>` | Return full session metadata, all expedientes, presentations, and parsing audit |
| `cipm search [QUERY]` | Full-text (FTS5) and faceted search with optional `--with-cima` and `--jsonl` |
| `cipm history <TERM>` | Chronological regulatory trajectory across sessions by drug, active ingredient, ATC, or CN |
| `cipm stats` | Aggregate acceptance/denial statistics (`--by atc1\|category\|criteria\|session`) |
| `cipm export` | Export all 5 normalized relational tables to CSV or Parquet |
| `cipm criteria [CODE]` | Official RDL 1/2015 legal criteria definitions (`a`–`f`, `Art. 92.2`, `93`, `96`, `96.2`, `98`) |
| `cipm schema` | Emit JSON Schemas for all public Pydantic v2 data models |

### 1. `cipm sync`

Discovers CIPM `Acuerdos` PDFs from the Ministry of Health portal, skips known broken links (e.g., portal copy-paste links pointing to a *Nota Informativa*), downloads uncached PDFs at `<= 1 req/s`, parses them with PyMuPDF, and performs TOC-vs-body cross-validation.

```bash
# Sync the 3 most recent valid CIPM sessions
cipm sync --limit 3

# Sync all sessions from session 250 onward
cipm sync --from-session 250

# Force re-download and re-parse of the latest session
cipm sync --limit 1 --force

# Inspect parsing audit extraction rates with jq
cipm sync --limit 5 | jq '.parsing_audit[] | {session: .session_number, era: .template_era, toc: .toc_items_count, extracted: .extracted_expedientes_count, rate: .extraction_rate}'
```

### 2. `cipm sessions` & `cipm session <NUM>`

```bash
# List cached sessions with acceptance counts
cipm sessions | jq '.sessions[] | {session: .session_number, date: .session_date, accepted: .accepted_count, denied: .denied_count, rate: .extraction_rate}'

# Inspect all denied expedientes in Session 275
cipm session 275 | jq '.expedientes[] | select(.decision == "denied") | {medicine: .medicine_heading, atc: .atc_code, criteria: .criteria_codes}'
```

### 3. `cipm search`

Supports free-text FTS5 queries combined with structured filters: `--cn`, `--atc`, `--atc-level1`, `--lab`, `--decision` (`accepted`|`denied`), `--category` (`new_medicine`|`new_indication`|`offer_alteration`|`allegations`|`unknown`), `--session`, `--criteria`, `--with-cima`, `--limit`, and `--jsonl`.

```bash
# Search oncology (ATC Level 1 = L) new indications approved in Session 275
cipm search --session 275 --atc-level1 L --category new_indication --decision accepted \
  | jq '.results[] | {medicine: .medicine_heading, atc: .atc_code, pvl: [.presentations[].pvl]}'

# Search by 6-digit Código Nacional and enrich live from AEMPS CIMA
cipm search --cn 706934 --with-cima \
  | jq '.results[0].presentations[] | {cn, pvl, cima_nregistro: .cima.nregistro, comercializado: .cima.comerc, huerfano: .cima.huerfano}'

# Stream denied agreements citing budgetary impact (criterion d) as NDJSON
cipm search --decision denied --criteria d --jsonl \
  | jq -c '{session: .session_number, medicine: .medicine_heading, atc: .atc_code}'
```

### 4. `cipm history <TERM>`

Tracks a medicine's longitudinal trajectory across sessions (e.g., initial denial → allegations → approval → new indications → price revisions).

```bash
# Full chronological trajectory for Opdivo (nivolumab)
cipm history Opdivo \
  | jq '.history[] | {session: .session_number, date: .session_date, decision, category, criteria: .criteria_codes}'

# Trajectory by 6-digit Código Nacional
cipm history 706934 | jq '.history[] | {session: .session_number, decision, pvl: .presentations[0].pvl}'
```

### 5. `cipm stats`

```bash
# Overall summary
cipm stats | jq '.summary'

# Acceptance rate by WHO ATC Level 1 therapeutic group
cipm stats --by atc1 | jq '.breakdown[] | {atc1: .atc_level1, label, total, acceptance_rate}'

# Frequency of RDL 1/2015 legal criteria across decisions
cipm stats --by criteria | jq '.breakdown'

# Per-session completeness and decision counts
cipm stats --by session | jq '.breakdown'
```

### 6. `cipm export`

Exports all **5 normalized relational tables** (`sessions`, `expedientes`, `presentations`, `expediente_criteria`, `audit_log`) with SHA-256 checksums in the returned JSON manifest.

```bash
# Export to UTF-8 CSV
cipm export --format csv --out ./cipm_dataset_csv

# Export to Apache Parquet (via PyArrow)
cipm export --format parquet --out ./cipm_dataset_parquet
```

### 7. `cipm criteria` & `cipm schema`

```bash
# Look up a specific RDL 1/2015 legal criterion
cipm criteria d
cipm criteria 96.2

# List all legal criteria definitions
cipm criteria

# Export JSON Schemas for all public models (ideal for agent tool-use validation)
cipm schema | jq '.models | keys'
```

---

## Agent-First Contract, Exit Codes & Politeness Policy

- **Strict `stdout` JSON**: Every successful invocation writes only valid UTF-8 JSON (or NDJSON with `--jsonl`) to `stdout` with **zero ANSI escape codes**, spinners, or banners.
- **Structured `stderr` logs & errors**: Progress events during `sync` are emitted as JSON lines to `stderr`. All errors emit a single structured JSON object to `stderr` while keeping `stdout` completely empty:
  ```json
  {"error": "CIPM session 9999 not found in local cache.", "code": "NOT_FOUND", "retries": []}
  ```
- **POSIX Exit Codes**:
  - `0` (`EXIT_OK`): Success.
  - `1` (`EXIT_DOMAIN`): Domain or query error (e.g., `NOT_FOUND`, `NO_RESULTS`, `INVALID_FILTER`, `INVALID_FORMAT`).
  - `2` (`EXIT_ERROR`): Invalid CLI usage (`USAGE_ERROR`), network/HTTP failure, or unexpected internal error.
- **Rate Limiting & Politeness**:
  - Identifies itself with `User-Agent: cipm-cli/0.1.0`.
  - Enforces a strict **>= 1.0 second** delay between HTTP requests to `sanidad.gob.es` and `cima.aemps.es`.
  - Respects `Retry-After` headers with exponential backoff on transient `429`/`5xx` responses and caches all PDFs and CIMA responses locally to minimize repeat traffic.

---

## Scientific Traceability & Data Provenance

Every extracted record preserves full end-to-end auditability for peer-reviewed reproducible research:

| Field | Scope | Description |
|---|---|---|
| `source_url` | Session / Expediente / Audit | Canonical Ministry of Health PDF URL |
| `pdf_sha256` | Session / Expediente / Audit | SHA-256 cryptographic digest of the exact source PDF bytes |
| `source_page` | Expediente / Presentation | 1-indexed page number in the source PDF |
| `parser_version` | Session / Expediente / Audit | Semantic version of the deterministic PDF parser |
| `extracted_at` | Session / Expediente / Audit | UTC ISO-8601 extraction timestamp |
| `parsing_audit` | `audit_log` table | Automated TOC-vs-body comparison (`toc_items_count`, `extracted_expedientes_count`, `extraction_rate`, `missing_from_body`, `extra_in_body`, `warnings`) |

### Normalized Relational Schema (5 Exported Tables)

1. **`sessions`**: Session-level metadata (`session_number`, `session_date`, `template_era`, `pdf_sha256`, `extraction_rate`, aggregate counts).
2. **`expedientes`**: Medicine-level dossiers (`id`, `session_number`, `decision`, `category`, `active_ingredient`, `atc_code`, expanded `atc_level1`–`atc_level5`, indications, `has_visado`, `is_hospital_use`, `is_hospital_dispensing`, `has_seguimed`, provenance fields).
3. **`presentations`**: Presentation-level pricing rows (`expediente_id`, 6-digit `cn`, `laboratory`, `medicine_name`, `format_desc`, `pvl`, `pvl_previous`, `criteria_raw`, `source_page`).
4. **`expediente_criteria`**: Tidy long-format bridge table (one row per `(expediente_id, criterion_code, source)`) for direct `GROUP BY` / `count()` analysis of RDL 1/2015 criteria.
5. **`audit_log`**: Complete TOC-vs-body completeness audit trail per sync run.

---

## Reproducible Analysis in R (`tidyverse` + `arrow`)

After exporting your synced dataset with `cipm export --format parquet --out ./cipm_parquet` (or `--format csv`), you can load the normalized tables directly in R for health economics and policy analysis:

```r
library(tidyverse)
library(arrow)

# 1. Load normalized Parquet tables (or use readr::read_csv() for CSV exports)
expedientes   <- read_parquet("cipm_parquet/expedientes.parquet")
presentations <- read_parquet("cipm_parquet/presentations.parquet")
criteria      <- read_parquet("cipm_parquet/expediente_criteria.parquet")
audit_log     <- read_parquet("cipm_parquet/audit_log.parquet")

# Verify parser completeness across synced Era 2 sessions
audit_log |>
  filter(toc_detected == 1) |>
  summarise(
    sessions = n(),
    mean_extraction_rate = mean(extraction_rate, na.rm = TRUE),
    min_extraction_rate  = min(extraction_rate, na.rm = TRUE)
  )

# 2. Acceptance rates by WHO ATC Level 1 therapeutic group
acceptance_by_atc1 <- expedientes |>
  filter(!is.na(atc_level1)) |>
  group_by(atc_level1) |>
  summarise(
    n_expedientes   = n(),
    n_accepted      = sum(decision == "accepted"),
    n_denied        = sum(decision == "denied"),
    acceptance_rate = round(n_accepted / n_expedientes, 3),
    .groups = "drop"
  ) |>
  arrange(desc(n_expedientes))

print(acceptance_by_atc1)

# 3. Frequency of RDL 1/2015 criteria (a–f) stratified by decision
criteria_freq <- criteria |>
  filter(criterion_code %in% c("a", "b", "c", "d", "e", "f")) |>
  distinct(expediente_id, criterion_code) |>
  inner_join(
    expedientes |> select(id, decision, category),
    by = c("expediente_id" = "id")
  ) |>
  count(criterion_code, decision, name = "n_expedientes") |>
  pivot_wider(names_from = decision, values_from = n_expedientes, values_fill = 0) |>
  mutate(total = accepted + denied) |>
  arrange(criterion_code)

print(criteria_freq)

# 4. PVL (EUR) distribution among approved presentations by ATC Level 1
pvl_distribution <- presentations |>
  filter(!is.na(pvl)) |>
  inner_join(
    expedientes |> select(id, decision, category, atc_level1),
    by = c("expediente_id" = "id")
  ) |>
  filter(decision == "accepted", !is.na(atc_level1)) |>
  group_by(atc_level1) |>
  summarise(
    n_presentations = n(),
    median_pvl_eur  = median(pvl),
    iqr_pvl_eur     = IQR(pvl),
    mean_pvl_eur    = mean(pvl),
    max_pvl_eur     = max(pvl),
    .groups = "drop"
  ) |>
  arrange(desc(median_pvl_eur))

print(pvl_distribution)
```

---

## Citation

If you use `cipm-cli` in academic research, policy reports, or health technology assessment (HTA) analyses, please cite it using the metadata in [`CITATION.cff`](CITATION.cff).

## License

MIT License. See [pyproject.toml](pyproject.toml).
