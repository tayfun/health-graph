"""Shared HTTP and raw-storage helpers for ingesters."""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

USER_AGENT = "health-graph/0.1"


def raw_dir() -> Path:
    return Path(os.environ.get("HG_RAW_DIR", "data/raw"))


def save_raw(source: str, key: str, content: str) -> str:
    """Store a source response unchanged and return its reference."""
    path = raw_dir() / source / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"{source}/{key}"


def client() -> httpx.Client:
    return httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


def get(http: httpx.Client, url: str, params: dict, retries: int = 4) -> httpx.Response:
    """GET with backoff on rate limits, transient server errors, and connections
    that time out or drop, also part way through the response."""
    for attempt in range(retries):
        try:
            response = http.get(url, params=params)
        except httpx.TransportError:
            if attempt == retries - 1:
                raise
        else:
            if response.status_code not in (429, 500, 502, 503, 504):
                response.raise_for_status()
                return response
        time.sleep(2**attempt)
    response.raise_for_status()
    return response
