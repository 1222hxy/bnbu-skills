"""Shared constants, HTML/URL sanitizers, and atomic I/O helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit
import uuid

ROOT = "https://ispace.bnbu.edu.cn"
ALLOWED_HOST = "ispace.bnbu.edu.cn"
CONFIG_FILENAME = "config.json"
CONFIG_ENV_VAR = "BNBU_ISPACE_CONFIG"
DEFAULT_SKILL_CONFIG = Path(__file__).resolve().parents[2] / CONFIG_FILENAME
DEFAULT_USER_CONFIG = Path.home() / ".config" / "bnbu-ispace" / CONFIG_FILENAME
LOCAL_TZ = timezone(timedelta(hours=8))
TIMEZONE_LABEL = "Asia/Shanghai (UTC+08:00)"

SECRET_QUERY_KEYS = frozenset({"token", "wstoken", "sesskey", "password", "access_token"})

WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class IspaceError(Exception):
    """Base error for iSpace operations (safe to surface to users without secrets)."""


class CredentialError(IspaceError):
    """Raised when loading credentials from config.json fails."""

    def __init__(self, message: str, *, code: str = "credential_error"):
        super().__init__(message)
        self.code = code


class AuthError(IspaceError):
    """Raised when iSpace rejects credentials or requires SSO web authentication."""


def clean_html_text(value: Any) -> str:
    raw = str(value or "")
    raw = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", raw, flags=re.S | re.I)
    raw = re.sub(r"<(?:br|/p|/div|/li|/tr)\b[^>]*>", "\n", raw, flags=re.I)
    stripped = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    lines = [" ".join(line.split()) for line in stripped.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def format_timestamp(timestamp: Any) -> str | None:
    if not timestamp:
        return None
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, LOCAL_TZ).isoformat()


def positive_id(value: Any) -> int | None:
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value):
        parsed = int(value)
        return parsed if parsed > 0 else None
    return None


def school_url(value: Any, base: str = ROOT + "/") -> str | None:
    """Return a same-origin HTTPS URL with credential query parameters and fragments stripped."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(urljoin(base, value.strip()))
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname != ALLOWED_HOST
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
    ):
        return None
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if any(key.casefold() in SECRET_QUERY_KEYS for key, _ in pairs):
        query = urlencode([(k, v) for k, v in pairs if k.casefold() not in SECRET_QUERY_KEYS])
    else:
        query = parsed.query
    return ROOT + parsed.path + (f"?{query}" if query else "")


class _AssetParser(HTMLParser):
    def __init__(self, context: str, base: str):
        super().__init__()
        self.context = context
        self.base = base
        self.results: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ("a", "img"):
            return
        attr_map = dict(attrs)
        raw_url = attr_map.get("href" if tag == "a" else "src")
        url = school_url(raw_url, self.base)
        if url:
            self.results.append({"context": self.context, "type": tag, "url": url})


def extract_source_assets(
    markup: Any,
    context: str,
    source_type: str,
    source_url: str,
    files: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> list[dict[str, Any]]:
    base = source_url or (ROOT + "/")
    parser = _AssetParser(context, base)
    parser.feed(str(markup or ""))
    parser.close()
    entries = parser.results

    by_url: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        by_url.setdefault(entry["url"], []).append(entry)

    for file_item in files:
        if not isinstance(file_item, dict):
            continue
        url = school_url(file_item.get("fileurl"), base)
        if not url:
            continue
        if url not in by_url:
            entry = {"context": context, "type": "attachment", "url": url}
            entries.append(entry)
            by_url[url] = [entry]
        for entry in by_url[url]:
            entry["filename"] = file_item.get("filename")

    return [
        {**entry, "sourceType": source_type, "sourceUrl": source_url}
        for entry in entries
    ]


def safe_warnings(result: Any) -> list[dict[str, Any]]:
    if not isinstance(result, dict):
        return []
    return [
        {k: warning.get(k) for k in ("item", "itemid", "warningcode", "message")}
        for warning in (result.get("warnings") or [])
        if isinstance(warning, dict)
    ]


def expect_dict_list(result: Any, source: str, key: str | None = None) -> list[dict[str, Any]]:
    values = result.get(key) if (key is not None and isinstance(result, dict)) else (None if key is not None else result)
    if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
        raise IspaceError(f"Unexpected {source} response structure.")
    return values


def write_json_atomic(path: Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
