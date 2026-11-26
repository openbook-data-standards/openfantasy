"""Minimal stdlib HTTP client helpers (GET/POST JSON and form posts)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Optional


class HttpError(RuntimeError):
    def __init__(self, status: int, url: str, body: str):
        self.status = status
        self.url = url
        self.body = body
        super().__init__(f"HTTP {status} for {url}: {body[:400]}")


def _open(request: urllib.request.Request, timeout: float) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:  # pragma: no cover - network path
        body = exc.read().decode("utf-8", "replace")
        raise HttpError(exc.code, request.full_url, body) from exc
    except urllib.error.URLError as exc:  # pragma: no cover - network path
        raise HttpError(0, request.full_url, str(exc.reason)) from exc


def request_json(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Mapping[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: float = 30.0,
) -> Any:
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    payload = _open(request, timeout)
    if not payload:
        return None
    return json.loads(payload.decode("utf-8"))


def post_form(
    url: str,
    fields: Mapping[str, Any],
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 30.0,
) -> Any:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    merged = {"Content-Type": "application/x-www-form-urlencoded"}
    merged.update(headers or {})
    return request_json(url, method="POST", headers=merged, data=body, timeout=timeout)
