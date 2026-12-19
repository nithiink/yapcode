"""Backend runtime configuration.

Single place where environment-driven settings are resolved: each setting reads
its environment variable when present, otherwise falls back to the default
defined here. The `.env` files are loaded first so values placed there are
honored regardless of which module imports config first.

Config location:

  * backend/.env  — the SINGLE source of truth for a clone (gitignored). The
                    setup wizard writes it, `yapcode config` edits it, and the
                    backend loads it directly — so the wizard's key works no
                    matter how the backend is started (run.sh, bare uvicorn,
                    launcher).
  * ~/.config/yapcode/.env — used ONLY by a read-only install (Homebrew), whose
                    wrapper sets YAPCODE_CONFIG_DIR because the Cellar can't host
                    a writable backend/.env. A normal clone never consults it.

VC_AUTH_TOKEN is never auto-loaded from either file — it is opt-in per run mode
(loopback-only `yapcode up`/run.sh stay tokenless; run-network.sh exports it
explicitly). See the access-control note below.
"""
from __future__ import annotations

import os
import re
import secrets
from urllib.parse import urlsplit

# backend/.env lives next to this file — resolved explicitly (not by CWD) so
# `uvicorn main:app` from any directory behaves the same.
_BACKEND_ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

# Out-of-tree config dir — consulted ONLY when YAPCODE_CONFIG_DIR is set (a
# Homebrew install). A normal clone uses backend/.env alone.
_config_dir_raw = os.getenv("YAPCODE_CONFIG_DIR")
_CONFIG_DIR = os.path.expanduser(_config_dir_raw) if _config_dir_raw else None
_CONFIG_ENV = os.path.join(_CONFIG_DIR, ".env") if _CONFIG_DIR else None
_CONFIG_ENV_DISPLAY = (
    _CONFIG_ENV.replace(os.path.expanduser("~"), "~", 1) if _CONFIG_ENV else None)

# Where each .env-provided variable came from, for the startup summary and
# actionable error messages. Values are display labels, never secrets.
ENV_SOURCES: dict[str, str] = {}

try:  # dotenv is present in the venv; stay importable without it (e.g. in tests)
    from dotenv import dotenv_values

    def _load_env_file(path: str | None, *, override: bool, label: str) -> None:
        """Apply a .env file to the environment, recording provenance.
        VC_AUTH_TOKEN is skipped (opt-in per run mode — see module docstring)."""
        if not path or not os.path.isfile(path):
            return
        for _k, _v in (dotenv_values(path) or {}).items():
            if _k == "VC_AUTH_TOKEN" or _v is None:
                continue
            if not override and (os.getenv(_k) or "").strip():
                continue  # fill-gaps: don't shadow an already-set value
            os.environ[_k] = _v
            ENV_SOURCES[_k] = label

    # backend/.env wins (override=True); the config dir only fills gaps and is
    # present only on Homebrew.
    _load_env_file(_BACKEND_ENV, override=True, label="backend/.env")
    _load_env_file(_CONFIG_ENV, override=False, label=_CONFIG_ENV_DISPLAY or "")
except Exception:
    pass


# --- config provenance (startup summary + actionable errors) -----------------

# Provider API keys the voice layer can mint sessions with (any one suffices).
VOICE_KEY_VARS: tuple[str, ...] = ("GEMINI_API_KEY", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY")


def _source_of(var: str) -> str:
    """Display label for where a variable's effective value came from."""
    if not (os.getenv(var) or "").strip():
        return "not set"
    return ENV_SOURCES.get(var, "process environment")


def voice_keys_found() -> list[tuple[str, str]]:
    """(var, source) for each configured voice provider key."""
    return [(v, _source_of(v)) for v in VOICE_KEY_VARS if (os.getenv(v) or "").strip()]


def env_files_checked() -> str:
    """Human-readable list of the .env locations consulted, with presence."""
    parts = [f"backend/.env ({'present' if os.path.isfile(_BACKEND_ENV) else 'not present'})"]
    if _CONFIG_ENV:  # only relevant for a Homebrew (YAPCODE_CONFIG_DIR) install
        parts.append(f"{_CONFIG_ENV_DISPLAY} "
                     f"({'present' if os.path.isfile(_CONFIG_ENV) else 'not found'})")
    return " and ".join(parts)


def missing_key_detail(var: str) -> str:
    """Actionable error body for a missing provider key/setting — says where we
    looked and how to fix it, instead of a bare 'not set'."""
    return (f"{var} is not set on the server. Looked in {env_files_checked()}. "
            f"Add it with `yapcode config`, or re-run the setup wizard (`yapcode up`).")


def summary() -> str:
    """One-line config provenance banner for startup logs. Names and sources
    only — never secret values."""
    keys = voice_keys_found()
    voice = ", ".join(f"{v} (from {src})" for v, src in keys) if keys else "NONE FOUND"
    token = (f"set (from {_source_of('VC_AUTH_TOKEN')}; required from ALL callers, "
             "including localhost)" if AUTH_TOKEN else "not set (loopback-only access)")
    roots = (os.getenv("ALLOWED_PROJECT_ROOTS") or "").strip() or "(not set)"
    return f"voice keys: {voice} · auth token: {token} · allowed roots: {roots}"


def _env_bool(name: str, default: bool) -> bool:
    """Read a boolean env var. Missing/empty -> default; otherwise truthy values
    are 1/true/yes/on (case-insensitive), everything else is False."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Repo root = parent of this backend/ directory.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Where interactive CLI session control dirs live (meta.json, events.jsonl,
# mode, settings.json, decisions/) — the on-disk storage rehydration reads.
# Defaults to a folder inside the project so it's easy to find, inspect, and
# edit (gitignored). Override with VC_SESSION_STORE to point anywhere, e.g.
# back to ~/.yapcode/tmux.
SESSION_STORE_DIR: str = os.path.abspath(os.path.expanduser(
    os.getenv("VC_SESSION_STORE") or os.path.join(_REPO_ROOT, ".yapcode", "tmux")
))


def allowed_project_roots() -> list[str]:
    """Realpath'd ALLOWED_PROJECT_ROOTS entries — the directory sandbox a session's
    cwd must live under. Realpath (not just abspath) so symlinked roots compare
    correctly against a realpath'd candidate."""
    raw = os.getenv("ALLOWED_PROJECT_ROOTS", "")
    return [os.path.realpath(os.path.expanduser(p)) for p in raw.split(",") if p.strip()]


def resolve_within_roots(path: str) -> str:
    """Realpath `path` and return it only if it is an existing directory contained
    in one of `allowed_project_roots()`; raise ValueError otherwise.

    Fails closed: with no roots configured nothing is allowed. This is the sink-side
    guard the session runners apply to a cwd before using it in any filesystem
    operation — defense in depth alongside session_manager.resolve_project_path,
    which resolves spoken folder references to an allowed path in the first place."""
    real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    for root in allowed_project_roots():
        # Kept as a bare `real.startswith(root)` (no `or`, no wrapping the receiver)
        # so CodeQL recognizes it as an allowed-prefix path-injection barrier.
        if real.startswith(root):
            tail = real[len(root):]
            if tail and not tail.startswith(os.sep):
                continue  # sibling like "<root>-evil", not actually under the root
            if not os.path.isdir(real):
                raise ValueError(f"not a directory: {path!r}")
            return real
    raise ValueError(f"directory is outside the allowed project roots: {path!r}")


# On backend shutdown, whether to KILL interactive CLI sessions (the old
# destroy-on-exit behavior) or DETACH and leave them running so the next startup
# can rehydrate them.
#
# Default: False -> detach ("let go, don't destroy"), so a restart preserves
# sessions. Set VC_KILL_SESSIONS_ON_SHUTDOWN=1 to restore the old behavior where
# stopping the backend kills every CLI session and removes its control dir.
KILL_SESSIONS_ON_SHUTDOWN: bool = _env_bool("VC_KILL_SESSIONS_ON_SHUTDOWN", False)


# --- Access control ---------------------------------------------------------
#
# The backend turns voice/tool calls into real command execution on this
# machine, so its endpoints (and the live-terminal WebSocket) must not be open
# to anyone who can reach the port. Two layers gate access:
#
#   1. A shared-secret token (VC_AUTH_TOKEN). When set, every sensitive endpoint
#      and the terminal WebSocket require it (header `X-VC-Token` / `Authorization:
#      Bearer` / `?token=`). When UNSET, only loopback (localhost) clients are
#      allowed and any remote caller is refused — so plain `run.sh` on localhost
#      needs zero config, while exposing the server to the LAN (run-network.sh)
#      forces a token to be set first. The token is required even from loopback
#      once configured, so the same-origin Next proxy can't be used to launder a
#      remote attacker's request into a trusted loopback call.
#
#   2. A CORS / WebSocket-Origin allowlist (replaces the old `*`) so a malicious
#      web page in the user's browser can't drive the backend cross-origin.
AUTH_TOKEN: str = (os.getenv("VC_AUTH_TOKEN") or "").strip()


def token_matches(provided: str | None) -> bool:
    """Constant-time compare of a presented token against VC_AUTH_TOKEN.
    Always False when no token is configured (callers fall back to loopback)."""
    if not AUTH_TOKEN or not provided:
        return False
    return secrets.compare_digest(provided, AUTH_TOKEN)


def _default_allowed_origins() -> list[str]:
    """Exact frontend origins that may call the backend cross-origin (the live
    terminal WS / debug stream are browser-direct). Localhost dev ports by
    default; extend with VC_ALLOWED_ORIGINS (comma-separated)."""
    base = [
        "http://localhost:3000", "http://127.0.0.1:3000",
        "https://localhost:3000", "https://127.0.0.1:3000",
    ]
    extra = [o.strip() for o in (os.getenv("VC_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
    # De-dupe, preserve order.
    seen: set[str] = set()
    out: list[str] = []
    for o in [*base, *extra]:
        if o not in seen:
            seen.add(o)
            out.append(o)
    return out


ALLOWED_ORIGINS: list[str] = _default_allowed_origins()

# Private-LAN origins (any port) are allowed by default so the phone/laptop can
# reach the backend over the LAN in network mode — mirrors next.config.mjs's
# allowedDevOrigins. The token is still required there, so this regex is a
# convenience for legitimate same-network devices, not the security boundary.
# Override or disable with VC_ALLOWED_ORIGIN_REGEX (set it empty to disable).
_DEFAULT_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|\[::1\]|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r")(:\d{1,5})?$"
)
_origin_regex_raw = os.getenv("VC_ALLOWED_ORIGIN_REGEX")
ALLOWED_ORIGIN_REGEX: str | None = (
    _DEFAULT_ORIGIN_REGEX if _origin_regex_raw is None else (_origin_regex_raw.strip() or None)
)
_ORIGIN_RE = re.compile(ALLOWED_ORIGIN_REGEX) if ALLOWED_ORIGIN_REGEX else None


def origin_allowed(origin: str | None) -> bool:
    """Whether a browser Origin header is permitted (used for the WebSocket
    handshake, where CORS middleware doesn't apply). An empty Origin (non-browser
    clients) returns False here; the WS path treats a missing Origin separately."""
    if not origin:
        return False
    if origin in ALLOWED_ORIGINS:
        return True
    # fullmatch (not match) so a trailing newline / extra suffix can't sneak past
    # the `$` anchor.
    return bool(_ORIGIN_RE and _ORIGIN_RE.fullmatch(origin))


# --- Host-header allowlist (DNS-rebinding defense) ---------------------------
#
# origin_allowed() above only fires when a browser actually sends an Origin
# header — and browsers OMIT Origin on same-origin GET / EventSource requests.
# In the default tokenless mode the backend trusts any loopback peer (see
# main._access_ok), so a DNS-rebinding page (its hostname rebound to 127.0.0.1)
# could issue an Origin-less same-origin GET against the browser-direct endpoints
# (/debug/stream, /debug/recent, ...) and read the pipeline event log. The Host
# header is the one signal that still distinguishes "browser talking to
# localhost:8000" from "browser talking to evil.com:8000 (rebound to 127.0.0.1)":
# the browser always sends it, and a rebound request carries the attacker's own
# domain. Validating it closes the leak regardless of whether Origin is present.

# Hostnames that always denote the local backend (the loopback interface).
_LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def _hostname_of(host_or_origin: str | None) -> str | None:
    """Hostname (no scheme, no port, no brackets) of a Host header or origin URL,
    lowercased, or None if it can't be parsed. A bare `host:port` is prefixed with
    `//` so urlsplit handles IPv6 literals and ports for us."""
    if not host_or_origin or not host_or_origin.strip():
        return None
    value = host_or_origin.strip()
    if "://" not in value:
        value = "//" + value
    try:
        return (urlsplit(value).hostname or "").lower() or None
    except ValueError:
        return None


def _allowed_hostnames() -> set[str]:
    """Host-header hostnames permitted beyond loopback: the hostnames of the
    configured frontend origins (so a LAN host that already works for Origin also
    works for Host) plus any explicit VC_ALLOWED_HOSTS entries (comma-separated)."""
    out: set[str] = set()
    for o in ALLOWED_ORIGINS:
        h = _hostname_of(o)
        if h:
            out.add(h)
    for raw in (os.getenv("VC_ALLOWED_HOSTS") or "").split(","):
        h = raw.strip().lower()
        if h:
            out.add(h)
    return out


def host_allowed(host_header: str | None) -> bool:
    """Whether a request's Host header names the local backend or a configured
    LAN host — defense-in-depth against DNS rebinding (see the note above).

    A missing/empty Host is not judged (returns True): HTTP/1.1 and browsers
    always send Host, so its absence means a non-browser client, which carries no
    ambient browser credentials and is left to the token/loopback auth. A Host
    that IS present but names anything other than loopback, a private-LAN host, or
    a configured hostname is rejected. The caller only acts on a present Host."""
    if not host_header or not host_header.strip():
        return True
    hostname = _hostname_of(host_header)
    if hostname is None:
        return False  # present but unparseable -> treat as hostile
    if hostname in _LOOPBACK_HOSTNAMES:
        return True
    if hostname in _allowed_hostnames():
        return True
    # Private-LAN hosts (any port) via the same regex that gates Origins.
    return bool(_ORIGIN_RE and _ORIGIN_RE.fullmatch(f"http://{hostname}"))
