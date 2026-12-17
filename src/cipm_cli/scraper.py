"""Scraper for the Spanish Ministry of Health CIPM agreements index page."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from cipm_cli.http_client import PoliteHttpClient
from cipm_cli.models import SessionLink

INDEX_URL = (
    "https://www.sanidad.gob.es/areas/farmacia/precios/"
    "comisionInteministerial/acuerdosNotasInformativas/home.htm"
)

ACUERDOS_RE = re.compile(
    r"(?i)^Acuerdos\s+(?:de\s+la\s+)?CIPM\s+(?:EXTRAORDINARIA\s+)?(\d+)\b"
)
EXTRAORDINARY_RE = re.compile(r"(?i)\bEXTRAORDINARIA\b")
BROKEN_NOTA_RE = re.compile(r"(?i)nota[_-]?informativa")


def parse_index_html(html: str, base_url: str = INDEX_URL) -> list[SessionLink]:
    """Parse CIPM index HTML into deduplicated SessionLink items sorted newest-first."""
    soup = BeautifulSoup(html, "html.parser")
    anchors = soup.select('section[role="main"] ul li a')
    if not anchors and not soup.select('section[role="main"]'):
        anchors = soup.select("ul li a")

    by_session: dict[int, SessionLink] = {}

    for anchor in anchors:
        raw_href = anchor.get("href")
        if not isinstance(raw_href, str) or not raw_href.strip():
            continue

        href = raw_href.strip()
        resolved_url = urljoin(base_url, href)
        parsed_path = urlparse(resolved_url).path.lower()
        if not parsed_path.endswith(".pdf"):
            continue

        title = " ".join(anchor.get_text(" ", strip=True).split())
        match = ACUERDOS_RE.match(title)
        if not match:
            continue

        session_number = int(match.group(1))
        is_extraordinary = bool(EXTRAORDINARY_RE.search(title))
        is_broken_link = bool(BROKEN_NOTA_RE.search(resolved_url))
        warning = (
            f"Broken Ministry portal link: '{title}' points to a Nota Informativa PDF ({resolved_url})."
            if is_broken_link
            else None
        )

        candidate = SessionLink(
            session_number=session_number,
            title=title,
            url=resolved_url,
            is_extraordinary=is_extraordinary,
            is_broken_link=is_broken_link,
            warning=warning,
        )

        existing = by_session.get(session_number)
        if existing is None or (existing.is_broken_link and not candidate.is_broken_link):
            by_session[session_number] = candidate

    return sorted(by_session.values(), key=lambda s: s.session_number, reverse=True)


def discover_sessions(client: PoliteHttpClient) -> list[SessionLink]:
    """Fetch the Ministry of Health CIPM index page and return discovered session links."""
    html = client.get_text(INDEX_URL)
    return parse_index_html(html, base_url=INDEX_URL)
