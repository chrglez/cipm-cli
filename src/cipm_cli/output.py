"""Structured JSON stdout/stderr output helpers and POSIX exit codes for cipm-cli."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any, NoReturn

from pydantic import BaseModel

from cipm_cli import REGULATORY_NOTICE
from cipm_cli.models import ErrorPayload

EXIT_OK = 0
EXIT_DOMAIN = 1
EXIT_ERROR = 2


def _json_default(obj: Any) -> Any:
    """Fallback JSON serializer for Pydantic models and other non-primitive types."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    return str(obj)


def _normalize_payload(payload: Any) -> Any:
    if isinstance(payload, BaseModel):
        return payload.model_dump(mode="json")
    return payload


def emit_json(payload: Any, *, include_notice: bool = True, jsonl: bool = False) -> None:
    """Write strictly valid UTF-8 JSON (or JSONL) to stdout."""
    data = _normalize_payload(payload)

    if jsonl and isinstance(data, list):
        for item in data:
            normalized = _normalize_payload(item)
            line = json.dumps(normalized, ensure_ascii=False, default=_json_default)
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
        return

    if include_notice and isinstance(data, dict) and "notice" not in data:
        data = {**data, "notice": REGULATORY_NOTICE}

    serialized = json.dumps(data, ensure_ascii=False, indent=2, default=_json_default)
    sys.stdout.write(serialized + "\n")
    sys.stdout.flush()


def emit_log(event: str, **fields: Any) -> None:
    """Write a structured JSON log line to stderr."""
    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "event": event,
        **fields,
    }
    line = json.dumps(record, ensure_ascii=False, default=_json_default)
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def emit_error(
    error: str,
    code: str,
    retries: list[str] | None = None,
    exit_code: int = EXIT_ERROR,
) -> NoReturn:
    """Write a structured JSON error payload to stderr and exit with a POSIX code."""
    payload = ErrorPayload(error=error, code=code, retries=retries or [])
    serialized = json.dumps(payload.model_dump(mode="json"), ensure_ascii=False)
    sys.stderr.write(serialized + "\n")
    sys.stderr.flush()
    sys.exit(exit_code)
