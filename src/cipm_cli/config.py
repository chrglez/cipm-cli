"""Cache and filesystem path configuration for cipm-cli."""

from __future__ import annotations

import os
from pathlib import Path


def get_cache_dir() -> Path:
    """Return the root cache directory respecting $CIPM_CACHE_DIR and $XDG_CACHE_HOME."""
    env_override = os.environ.get("CIPM_CACHE_DIR")
    if env_override:
        base = Path(env_override).expanduser()
    else:
        xdg = os.environ.get("XDG_CACHE_HOME")
        if xdg:
            base = Path(xdg).expanduser() / "cipm-cli"
        else:
            base = Path.home() / ".cache" / "cipm-cli"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_pdfs_dir() -> Path:
    """Return the directory where downloaded CIPM PDFs are cached."""
    pdfs = get_cache_dir() / "pdfs"
    pdfs.mkdir(parents=True, exist_ok=True)
    return pdfs


def get_db_path() -> Path:
    """Return the path to the normalized SQLite database."""
    return get_cache_dir() / "cipm.db"
