"""Read-only Moodle Web Service client with local config.json authentication."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .util import (
    ALLOWED_HOST,
    AuthError,
    CONFIG_ENV_VAR,
    CredentialError,
    DEFAULT_SKILL_CONFIG,
    DEFAULT_USER_CONFIG,
    IspaceError,
    ROOT,
    school_url,
)

# Explicit read-only allowlist. Never add state-mutating functions (start_attempt,
# process_attempt, submit, view, add_discussion, etc.).
READ_ONLY_FUNCTIONS = frozenset(
    {
        "core_webservice_get_site_info",
        "core_enrol_get_users_courses",
        "core_course_get_contents",
        "core_course_get_course_module",
        "core_calendar_get_calendar_events",
        "mod_assign_get_assignments",
        "mod_quiz_get_quizzes_by_courses",
        "mod_quiz_get_user_attempts",
        "mod_quiz_get_attempt_review",
        "mod_quiz_get_quiz_access_information",
        "mod_forum_get_forums_by_courses",
        "mod_forum_get_forum_discussions",
    }
)


class _SchoolRedirectsOnly(HTTPRedirectHandler):
    """Block cross-origin redirects so credentials and tokens never leave the school host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.hostname != ALLOWED_HOST or parsed.port not in (None, 443):
            raise AuthError(
                f"Redirected outside {ALLOWED_HOST} (HTTP {code}); "
                "SSO web login may be required. No credentials were forwarded."
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = build_opener(_SchoolRedirectsOnly())


def resolve_config_path(config_path: Path | str | None = None) -> Path:
    """Locate config.json from explicit argument, environment variable, or default locations."""
    if config_path is not None:
        explicit = Path(config_path).expanduser()
        if explicit.is_file():
            return explicit
        raise CredentialError(
            f"Config file not found at '{explicit}'. Create it from config.example.json with username and password.",
            code="config_not_found",
        )

    env_value = os.environ.get(CONFIG_ENV_VAR, "").strip()
    if env_value:
        env_path = Path(env_value).expanduser()
        if env_path.is_file():
            return env_path
        raise CredentialError(
            f"Config file specified by {CONFIG_ENV_VAR} was not found at '{env_path}'.",
            code="config_not_found",
        )

    candidates = (DEFAULT_SKILL_CONFIG, DEFAULT_USER_CONFIG)
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    searched = ", ".join(str(p) for p in candidates)
    raise CredentialError(
        f"No config.json found (searched: {searched}). "
        "Copy config.example.json to config.json and fill in your iSpace username and password, "
        f"or pass --config / set {CONFIG_ENV_VAR}.",
        code="config_not_found",
    )


def load_credentials(config_path: Path | str | None = None) -> tuple[str, str]:
    """Read username and password from a local config.json file."""
    path = resolve_config_path(config_path)
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise CredentialError(
            f"Unable to read config file '{path}': {error.strerror or error}",
            code="config_read_error",
        ) from None

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        raise CredentialError(
            f"Config file '{path}' is not valid JSON.",
            code="config_invalid_json",
        ) from None

    if not isinstance(data, dict):
        raise CredentialError(
            f"Config file '{path}' must contain a JSON object with 'username' and 'password'.",
            code="config_invalid_json",
        )

    raw_username = data.get("username")
    username = raw_username.strip() if isinstance(raw_username, str) else ""
    if not username:
        raise CredentialError(
            f"Config file '{path}' is missing a non-empty string 'username'.",
            code="credential_missing_username",
        )

    password = data.get("password")
    if not isinstance(password, str) or not password:
        raise CredentialError(
            f"Config file '{path}' is missing a non-empty string 'password'.",
            code="credential_missing_password",
        )

    return username, password


def _safe_error_code(payload: dict[str, Any]) -> str:
    raw = str(payload.get("errorcode") or payload.get("exception") or "unknown")
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", raw)
    return cleaned or "unknown"


class Client:
    """Thread-safe read-only Moodle REST client for BNBU iSpace."""

    def __init__(
        self,
        *,
        timeout: int = 30,
        opener: Any = None,
        token: str | None = None,
        config_path: Path | str | None = None,
    ):
        self.timeout = timeout
        self._opener = opener or _OPENER
        self.token: str | None = token
        if self.token is None:
            self._authenticate(config_path=config_path)

    def _authenticate(self, *, config_path: Path | str | None = None) -> None:
        username, password = load_credentials(config_path=config_path)
        try:
            result = self._post(
                "/login/token.php",
                {
                    "username": username,
                    "password": password,
                    "service": "moodle_mobile_app",
                },
            )
        finally:
            del username, password
        token = result.get("token") if isinstance(result, dict) else None
        if not token:
            raise AuthError("iSpace login returned no API token; verify credentials or SSO status.")
        self.token = str(token)

    def close(self) -> None:
        self.token = None

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _post(self, path: str, params: dict[str, Any]) -> Any:
        request = Request(
            ROOT + path,
            data=urlencode(params).encode("utf-8"),
            headers={"User-Agent": "BNBU-iSpace-ReadOnly/2.0"},
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                content_type = (response.headers.get("Content-Type") or "").lower()
                raw_body = response.read()
        except HTTPError as error:
            raise IspaceError(f"HTTP {error.code} ({error.reason}) at {path}") from None
        except (TimeoutError, socket.timeout):
            raise IspaceError(f"Request timed out after {self.timeout}s at {path}") from None
        except URLError as error:
            reason = type(error.reason).__name__ if error.reason else "URLError"
            raise IspaceError(f"Network error ({reason}) at {path}") from None
        except OSError as error:
            raise IspaceError(f"Connection error ({type(error).__name__}) at {path}") from None

        try:
            result = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            if "html" in content_type or raw_body.lstrip().startswith(b"<"):
                raise AuthError(
                    f"Server returned HTML instead of JSON at {path}; SSO or web login may be required."
                ) from None
            raise IspaceError(f"Invalid JSON response at {path}") from None

        if isinstance(result, dict) and (result.get("exception") or result.get("error")):
            code = _safe_error_code(result)
            if code in {"invalidlogin", "invalidtoken", "accessexception", "forcepasswordchangenotice"}:
                raise AuthError(f"iSpace authentication error: {code}")
            raise IspaceError(f"API error: {code}")
        return result

    def call(self, name: str, **params: Any) -> Any:
        if name not in READ_ONLY_FUNCTIONS:
            raise IspaceError(f"Operation '{name}' is not on the read-only allowlist.")
        if not self.token:
            raise AuthError("Client is not authenticated.")
        return self._post(
            "/webservice/rest/server.php",
            {
                **params,
                "wstoken": self.token,
                "wsfunction": name,
                "moodlewsrestformat": "json",
            },
        )

    def download_file(
        self,
        url: str,
        destination: Path,
        *,
        max_bytes: int = 50 * 1024 * 1024,
    ) -> int:
        if not self.token:
            raise AuthError("Client is not authenticated.")
        clean_url = school_url(url)
        parsed = urlsplit(clean_url) if clean_url else None
        if not clean_url or not parsed or not parsed.path.startswith("/webservice/pluginfile.php/"):
            raise IspaceError("Only same-origin /webservice/pluginfile.php/ URLs can be downloaded.")

        sep = "&" if parsed.query else "?"
        authenticated_url = f"{clean_url}{sep}{urlencode({'token': self.token})}"
        request = Request(authenticated_url, headers={"User-Agent": "BNBU-iSpace-ReadOnly/2.0"})

        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                content_type = (response.headers.get("Content-Type") or "").lower()
                if "application/json" in content_type:
                    body = response.read(65536)
                    try:
                        payload = json.loads(body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        payload = None
                    if isinstance(payload, dict) and (payload.get("error") or payload.get("exception")):
                        raise IspaceError(
                            f"Server rejected file download: {_safe_error_code(payload)}"
                        )
                    # Genuine JSON file (e.g. .json course resource)
                    if len(body) > max_bytes:
                        raise IspaceError(f"File exceeded size limit ({max_bytes} bytes).")
                    with destination.open("wb") as out:
                        out.write(body)
                        total = len(body)
                        while chunk := response.read(1024 * 1024):
                            total += len(chunk)
                            if total > max_bytes:
                                raise IspaceError(f"File exceeded size limit ({max_bytes} bytes).")
                            out.write(chunk)
                    return total

                with destination.open("wb") as out:
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > max_bytes:
                            raise IspaceError(f"File exceeded size limit ({max_bytes} bytes).")
                        out.write(chunk)
        except IspaceError:
            raise
        except HTTPError as error:
            raise IspaceError(f"File download failed: HTTP {error.code} ({error.reason})") from None
        except (TimeoutError, socket.timeout):
            raise IspaceError(f"File download timed out after {self.timeout}s") from None
        except URLError as error:
            reason = type(error.reason).__name__ if error.reason else "URLError"
            raise IspaceError(f"File download network error ({reason})") from None
        except OSError as error:
            raise IspaceError(f"File write/connection error ({type(error).__name__}: {error.strerror or error})") from None

        return total
