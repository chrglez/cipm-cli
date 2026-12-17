"""End-to-end subprocess CLI contract tests for cipm-cli."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from cipm_cli import REGULATORY_NOTICE, __version__


def _run_cipm(args: list[str], cache_dir: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CIPM_CACHE_DIR"] = str(cache_dir)
    return subprocess.run(
        [sys.executable, "-m", "cipm_cli.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _assert_no_ansi(text: str) -> None:
    assert "\x1b" not in text, f"Unexpected ANSI escape code in output: {text!r}"


def test_version_json_contract(cache_dir: Path) -> None:
    proc = _run_cipm(["--version"], cache_dir)
    assert proc.returncode == 0
    _assert_no_ansi(proc.stdout)
    data = json.loads(proc.stdout)
    assert data["version"] == __version__
    assert data["notice"] == REGULATORY_NOTICE


def test_sessions_and_session_detail(cache_dir: Path) -> None:
    proc = _run_cipm(["sessions"], cache_dir)
    assert proc.returncode == 0
    _assert_no_ansi(proc.stdout)
    data = json.loads(proc.stdout)
    assert data["count"] == 5
    assert data["notice"] == REGULATORY_NOTICE
    assert [s["session_number"] for s in data["sessions"]] == [275, 253, 235, 210, 191]

    proc_275 = _run_cipm(["session", "275"], cache_dir)
    assert proc_275.returncode == 0
    _assert_no_ansi(proc_275.stdout)
    detail = json.loads(proc_275.stdout)
    assert detail["notice"] == REGULATORY_NOTICE
    assert detail["session"]["session_number"] == 275
    assert len(detail["expedientes"]) == 36
    assert detail["audit"]["extraction_rate"] == 1.0


def test_search_json_and_jsonl(cache_dir: Path) -> None:
    proc = _run_cipm(["search", "Quadrixam", "--session", "275"], cache_dir)
    assert proc.returncode == 0
    _assert_no_ansi(proc.stdout)
    data = json.loads(proc.stdout)
    assert data["notice"] == REGULATORY_NOTICE
    assert data["count"] == 1
    assert data["results"][0]["atc_code"] == "C09BX06"

    proc_jsonl = _run_cipm(["search", "--session", "275", "--decision", "denied", "--jsonl"], cache_dir)
    assert proc_jsonl.returncode == 0
    _assert_no_ansi(proc_jsonl.stdout)
    lines = [line for line in proc_jsonl.stdout.splitlines() if line.strip()]
    assert len(lines) == 9
    parsed_lines = [json.loads(line) for line in lines]
    assert all(item["decision"] == "denied" for item in parsed_lines)


def test_history_stats_criteria_schema_and_export(cache_dir: Path, tmp_path: Path) -> None:
    proc_hist = _run_cipm(["history", "Opdivo"], cache_dir)
    assert proc_hist.returncode == 0
    _assert_no_ansi(proc_hist.stdout)
    hist = json.loads(proc_hist.stdout)
    assert hist["notice"] == REGULATORY_NOTICE
    assert hist["count"] >= 4

    proc_stats = _run_cipm(["stats", "--by", "atc1"], cache_dir)
    assert proc_stats.returncode == 0
    _assert_no_ansi(proc_stats.stdout)
    stats = json.loads(proc_stats.stdout)
    assert stats["notice"] == REGULATORY_NOTICE
    assert stats["by"] == "atc1"
    assert len(stats["breakdown"]) > 0

    proc_crit_one = _run_cipm(["criteria", "a"], cache_dir)
    assert proc_crit_one.returncode == 0
    _assert_no_ansi(proc_crit_one.stdout)
    crit_a = json.loads(proc_crit_one.stdout)
    assert crit_a["notice"] == REGULATORY_NOTICE
    assert crit_a["code"] == "a"

    proc_crit_all = _run_cipm(["criteria"], cache_dir)
    assert proc_crit_all.returncode == 0
    _assert_no_ansi(proc_crit_all.stdout)
    crit_all = json.loads(proc_crit_all.stdout)
    assert crit_all["notice"] == REGULATORY_NOTICE
    assert crit_all["count"] >= 10

    proc_schema = _run_cipm(["schema"], cache_dir)
    assert proc_schema.returncode == 0
    _assert_no_ansi(proc_schema.stdout)
    schema = json.loads(proc_schema.stdout)
    assert schema["notice"] == REGULATORY_NOTICE
    assert "Expediente" in schema["models"]
    assert "Presentation" in schema["models"]

    out_dir = tmp_path / "cli_export"
    proc_export = _run_cipm(["export", "--format", "csv", "--out", str(out_dir)], cache_dir)
    assert proc_export.returncode == 0
    _assert_no_ansi(proc_export.stdout)
    manifest = json.loads(proc_export.stdout)
    assert manifest["notice"] == REGULATORY_NOTICE
    assert manifest["format"] == "csv"
    assert len(manifest["tables"]) == 5


def test_domain_errors_exit_code_1_and_json_stderr(cache_dir: Path) -> None:
    for args in (
        ["session", "9999"],
        ["criteria", "zzz"],
        ["search", "nonexistentdrugxyz"],
        ["history", "nonexistentdrugxyz"],
        ["stats", "--by", "invalid"],
    ):
        proc = _run_cipm(args, cache_dir)
        assert proc.returncode == 1, f"Expected exit 1 for {args}, got {proc.returncode}"
        assert proc.stdout == "", f"Expected empty stdout on error for {args}, got {proc.stdout!r}"
        _assert_no_ansi(proc.stderr)
        err = json.loads(proc.stderr)
        assert isinstance(err["error"], str) and err["error"]
        assert isinstance(err["code"], str) and err["code"]
        assert err["retries"] == []


def test_usage_errors_exit_code_2_and_json_stderr(cache_dir: Path) -> None:
    for args in (
        ["--unknown-flag"],
        ["session", "not-an-int"],
        ["export"],  # missing required --format and --out
        ["unknown-subcommand"],
    ):
        proc = _run_cipm(args, cache_dir)
        assert proc.returncode == 2, f"Expected exit 2 for {args}, got {proc.returncode}"
        assert proc.stdout == "", f"Expected empty stdout on usage error for {args}, got {proc.stdout!r}"
        _assert_no_ansi(proc.stderr)
        err = json.loads(proc.stderr)
        assert isinstance(err["error"], str) and err["error"]
        assert isinstance(err["code"], str) and err["code"]
        assert err["retries"] == []
