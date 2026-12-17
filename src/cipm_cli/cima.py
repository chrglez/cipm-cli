"""AEMPS CIMA REST API client with SQLite caching."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from cipm_cli.http_client import PoliteHttpClient
from cipm_cli.models import CimaInfo

if TYPE_CHECKING:
    from cipm_cli.db import CipmDatabase

CIMA_URL = "https://cima.aemps.es/cima/rest/medicamento"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_doc_urls(docs: Any) -> tuple[str | None, str | None]:
    ficha_tecnica_url: str | None = None
    prospecto_url: str | None = None
    if not isinstance(docs, list):
        return ficha_tecnica_url, prospecto_url

    for doc in docs:
        if not isinstance(doc, dict):
            continue
        tipo = doc.get("tipo")
        url = doc.get("url") or doc.get("urlHtml")
        if not isinstance(url, str) or not url.strip():
            continue
        if tipo == 1 and ficha_tecnica_url is None:
            ficha_tecnica_url = url.strip()
        elif tipo == 2 and prospecto_url is None:
            prospecto_url = url.strip()

    return ficha_tecnica_url, prospecto_url


def normalize_cima_payload(cn: str, raw: dict[str, Any] | None) -> CimaInfo:
    """Normalize a raw CIMA REST API JSON dict (or None) into a CimaInfo model."""
    fetched_at = _utc_now_iso()
    if not raw or not isinstance(raw, dict):
        return CimaInfo(cn=cn, found=False, fetched_at=fetched_at)

    forma_obj = raw.get("formaFarmaceutica")
    forma_name = forma_obj.get("nombre") if isinstance(forma_obj, dict) else None
    atcs_raw = raw.get("atcs")
    atcs = [item for item in atcs_raw if isinstance(item, dict)] if isinstance(atcs_raw, list) else []
    ficha_url, prospecto_url = _extract_doc_urls(raw.get("docs"))

    return CimaInfo(
        cn=cn,
        found=True,
        nregistro=raw.get("nregistro"),
        nombre=raw.get("nombre"),
        pactivos=raw.get("pactivos"),
        labtitular=raw.get("labtitular"),
        labcomercializador=raw.get("labcomercializador"),
        cpresc=raw.get("cpresc"),
        comerc=raw.get("comerc"),
        receta=raw.get("receta"),
        generico=raw.get("generico"),
        biosimilar=raw.get("biosimilar"),
        huerfano=raw.get("huerfano"),
        triangulo=raw.get("triangulo"),
        psum=raw.get("psum"),
        ema=raw.get("ema"),
        forma_farmaceutica=forma_name,
        atcs=atcs,
        ficha_tecnica_url=ficha_url,
        prospecto_url=prospecto_url,
        fetched_at=fetched_at,
    )


def fetch_cima_by_cn(
    cn: str,
    client: PoliteHttpClient,
    db: CipmDatabase | None = None,
) -> CimaInfo:
    """Fetch normalized CIMA metadata for a 6-digit CN, using SQLite cache when available."""
    normalized_cn = cn.strip()

    if db is not None:
        cached = db.get_cima_cache(normalized_cn)
        if cached is not None:
            return CimaInfo.model_validate(cached)

    url = f"{CIMA_URL}?{urlencode({'cn': normalized_cn})}"
    raw = client.get_json(url, allow_empty=True)
    info = normalize_cima_payload(normalized_cn, raw if isinstance(raw, dict) else None)

    if db is not None:
        db.put_cima_cache(normalized_cn, info.model_dump(mode="json"))

    return info
