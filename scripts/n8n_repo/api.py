"""Shared client for n8n's Public REST API.

Config comes from N8N_BASE_URL / N8N_API_KEY / N8N_REQUEST_TIMEOUT, read from
the repo-root .env (see .env.example) with real environment variables winning
over it. Every script that talks to a live instance goes through here rather
than rolling its own urllib call.

`api_call` logs and exits on any non-2xx, which is what a script wants almost
always. Pass fatal=False to have it raise ApiError instead -- needed by callers
that expect a 4xx and want to act on it (a 404 that means "not created yet", a
409 that means "archive it first").
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from n8n_repo.envfile import load_env_file
from n8n_repo.logutil import log_debug, log_fatal

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TIMEOUT = 30
API_BASE_PATH = "/api/v1"


class ApiError(Exception):
    """A non-2xx response, surfaced instead of exiting."""

    def __init__(self, status: int, body: str, message: str | None = None):
        super().__init__(message or f"HTTP {status}: {body}")
        self.status = status
        self.body = body

    def detail(self) -> str:
        """The server's own 'message' field if it sent JSON, else the raw body."""
        try:
            parsed = json.loads(self.body)
        except (ValueError, TypeError):
            return self.body
        if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
            return parsed["message"]
        return self.body


def load_config() -> dict:
    env_file_values = load_env_file(REPO_ROOT / ".env")

    def get(key: str, default: str | None = None) -> str | None:
        return os.environ.get(key, env_file_values.get(key, default))

    base_url = get("N8N_BASE_URL")
    api_key = get("N8N_API_KEY")
    if not base_url or not api_key:
        log_fatal(
            "N8N_BASE_URL and N8N_API_KEY must be set, either in the environment "
            f"or in {REPO_ROOT / '.env'} (copy {REPO_ROOT / '.env.example'} to get started)"
        )

    timeout_raw = get("N8N_REQUEST_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else DEFAULT_TIMEOUT
    except ValueError:
        log_fatal(f"N8N_REQUEST_TIMEOUT must be a number, got: {timeout_raw!r}")

    return {"base_url": base_url.rstrip("/"), "api_key": api_key, "timeout": timeout}


def api_call(
    config: dict,
    method: str,
    path: str,
    params: dict | None = None,
    body: dict | None = None,
    fatal: bool = True,
):
    url = f"{config['base_url']}{API_BASE_PATH}{path}"
    if params:
        # quote, not the default quote_plus: the data-table rows endpoints reject a
        # `filter` whose spaces arrive as '+' ("must be url encoded").
        url += "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    log_debug(f"{method} {url}")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-N8N-API-KEY": config["api_key"], "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=config["timeout"]) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        if not fatal:
            raise ApiError(e.code, detail) from None
        if e.code == 401:
            log_fatal(f"Unauthorized (401) -- check N8N_API_KEY.\n{detail}")
        log_fatal(f"{method} {path} failed with HTTP {e.code}.\n{detail}")
    except urllib.error.URLError as e:
        log_fatal(f"could not reach {config['base_url']}: {e.reason}")


def api_get(config: dict, path: str, params: dict | None = None):
    return api_call(config, "GET", path, params=params)
