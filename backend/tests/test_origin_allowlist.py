"""Regression tests for config.origin_allowed() — the cross-origin gate for the
browser-direct terminal WebSocket / debug SSE (where CORS middleware does not apply).

Guards against the tokenless-mode hole where the broad LAN/any-port regex let any
other localhost port or LAN host drive the command-executing backend. In tokenless
(default loopback) mode the Origin allowlist is the ONLY boundary, so it must admit
only the exact configured frontend origins; the regex convenience applies solely when
VC_AUTH_TOKEN is set (where the token is the real boundary).

Only imports `config` (stdlib-only), so it runs without the full backend test stack.
"""
import importlib

import config


def _reload():
    return importlib.reload(config)


def test_tokenless_mode_rejects_other_localhost_ports_and_lan(monkeypatch):
    monkeypatch.delenv("VC_AUTH_TOKEN", raising=False)
    cfg = _reload()
    assert cfg.AUTH_TOKEN == ""
    # Exact configured frontend origins still pass.
    assert cfg.origin_allowed("http://localhost:3000") is True
    assert cfg.origin_allowed("http://127.0.0.1:3000") is True
    # Any other localhost port / LAN host must be rejected when no token is set.
    assert cfg.origin_allowed("http://localhost:5173") is False
    assert cfg.origin_allowed("http://127.0.0.1:8080") is False
    assert cfg.origin_allowed("http://192.168.1.50:8080") is False
    assert cfg.origin_allowed("http://10.0.0.9") is False
    # Public origins are rejected regardless.
    assert cfg.origin_allowed("https://evil.com") is False
    # Empty / missing Origin is not an allowed browser origin.
    assert cfg.origin_allowed(None) is False
    assert cfg.origin_allowed("") is False


def test_network_mode_keeps_lan_convenience_when_token_set(monkeypatch):
    monkeypatch.setenv("VC_AUTH_TOKEN", "secret-token")
    cfg = _reload()
    assert cfg.AUTH_TOKEN == "secret-token"
    # With a token, the regex convenience for same-network devices applies again
    # (the token itself is the real boundary at this layer).
    assert cfg.origin_allowed("http://localhost:3000") is True
    assert cfg.origin_allowed("http://localhost:5173") is True
    assert cfg.origin_allowed("http://192.168.1.50:8080") is True
    # Public origins are still rejected.
    assert cfg.origin_allowed("https://evil.com") is False


def teardown_module(module):
    # Restore the module to its ambient-env state for any later-importing tests.
    importlib.reload(config)
