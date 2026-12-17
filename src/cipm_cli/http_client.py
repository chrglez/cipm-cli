"""Polite HTTP client with rate limiting, bounded retries, and block detection."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from cipm_cli import USER_AGENT

BLOCKED_STATUS_CODES = frozenset({403, 429, 503})
TRANSIENT_STATUS_CODES = frozenset({500, 502, 504})


class HttpClientError(Exception):
    """Base HTTP client error with machine-readable code and retry audit trail."""

    def __init__(
        self,
        message: str,
        code: str = "HTTP_ERROR",
        retries: list[str] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retries = list(retries) if retries else []
        self.status_code = status_code


class BlockedError(HttpClientError):
    """Raised immediately (without retries) on HTTP 403, 429, or 503 responses."""


class PoliteHttpClient:
    """Rate-limited synchronous HTTP client for sanidad.gob.es and AEMPS CIMA."""

    def __init__(
        self,
        *,
        min_interval: float = 1.0,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        user_agent: str = USER_AGENT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.min_interval = max(0.0, min_interval)
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.0, backoff_base)
        self._last_request_ts: float | None = None
        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            transport=transport,
        )

    def __enter__(self) -> PoliteHttpClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying httpx client."""
        self._client.close()

    def _respect_rate_limit(self) -> None:
        if self._last_request_ts is not None and self.min_interval > 0:
            elapsed = time.monotonic() - self._last_request_ts
            remaining = self.min_interval - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_ts = time.monotonic()

    def _request_with_retries(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        allow_status: set[int] | None = None,
    ) -> httpx.Response:
        retries: list[str] = []
        allowed = allow_status or set()

        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit()
            try:
                response = self._client.request(method, url, headers=headers)
            except (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ) as exc:
                reason = f"attempt {attempt + 1}: {type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    retries.append(reason)
                    delay = self.backoff_base * (2**attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise HttpClientError(
                    f"Network error fetching {url}: {exc}",
                    code="NETWORK_ERROR",
                    retries=retries,
                ) from exc
            except httpx.HTTPError as exc:
                raise HttpClientError(
                    f"HTTP error fetching {url}: {exc}",
                    code="HTTP_ERROR",
                    retries=retries,
                ) from exc

            status = response.status_code

            if status in BLOCKED_STATUS_CODES:
                raise BlockedError(
                    f"Blocked or rate-limited (HTTP {status}) when requesting {url}",
                    code=f"HTTP_{status}",
                    retries=retries,
                    status_code=status,
                )

            if status in allowed or 200 <= status < 300:
                return response

            if status in TRANSIENT_STATUS_CODES:
                reason = f"attempt {attempt + 1}: HTTP {status}"
                if attempt < self.max_retries:
                    retries.append(reason)
                    delay = self.backoff_base * (2**attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise HttpClientError(
                    f"Transient HTTP {status} persisted after {self.max_retries} retries for {url}",
                    code=f"HTTP_{status}",
                    retries=retries,
                    status_code=status,
                )

            raise HttpClientError(
                f"HTTP {status} when requesting {url}",
                code=f"HTTP_{status}",
                retries=retries,
                status_code=status,
            )

        raise HttpClientError(
            f"Exhausted retries requesting {url}",
            code="NETWORK_ERROR",
            retries=retries,
        )

    def get_text(self, url: str) -> str:
        """Fetch a URL and return its decoded text body."""
        response = self._request_with_retries("GET", url)
        return response.text

    def get_json(
        self,
        url: str,
        *,
        allow_empty: bool = False,
    ) -> dict[str, Any] | list[Any] | None:
        """Fetch a URL and parse its JSON body.

        When allow_empty=True, HTTP 204/404 or an empty body returns None.
        """
        allow_status = {204, 404} if allow_empty else set()
        response = self._request_with_retries(
            "GET",
            url,
            headers={"Accept": "application/json"},
            allow_status=allow_status,
        )
        if allow_empty and (response.status_code in {204, 404} or not response.content.strip()):
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise HttpClientError(
                f"Invalid JSON response from {url}: {exc}",
                code="INVALID_JSON",
                status_code=response.status_code,
            ) from exc

    def download_file(self, url: str, dest_path: Path) -> Path:
        """Download a binary file atomically to dest_path."""
        response = self._request_with_retries("GET", url)
        if not response.content:
            raise HttpClientError(
                f"Empty response body when downloading {url}",
                code="EMPTY_DOWNLOAD",
                status_code=response.status_code,
            )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
        try:
            tmp_path.write_bytes(response.content)
            tmp_path.replace(dest_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return dest_path
