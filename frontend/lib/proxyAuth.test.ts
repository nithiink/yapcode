// Host-allowlist (anti DNS-rebinding) tests for the /api/* proxy guard.
// Run with Node's built-in runner (no deps):
//     node --test lib/proxyAuth.test.ts     # from frontend/
//
// We test the framework-free hostnameAllowed() directly (proxyAuth's
// isAllowedHost is a one-line wrapper that passes req.headers.get("host") in).

import { test } from "node:test";
import assert from "node:assert/strict";
import { hostnameAllowed } from "./hostAllowlist.ts";

test("loopback hosts are allowed (any port)", () => {
  for (const h of ["localhost:3000", "127.0.0.1:3000", "localhost", "[::1]:3000", "127.0.0.1:8000"]) {
    assert.equal(hostnameAllowed(h), true, h);
  }
});

test("private-LAN hosts are allowed (phone/network flow)", () => {
  for (const h of ["192.168.1.5:3000", "10.0.0.5:3000", "172.16.4.2:3000"]) {
    assert.equal(hostnameAllowed(h), true, h);
  }
});

test("a rebound attacker domain in Host is rejected", () => {
  // DNS rebinding: the request is same-origin (Sec-Fetch-Site says so) but the
  // Host header still carries the attacker's domain.
  for (const h of ["evil.example:3000", "attacker.com", "foo.localhost:3000", "169.254.1.1:3000", "8.8.8.8:3000"]) {
    assert.equal(hostnameAllowed(h), false, h);
  }
});

test("a missing Host header is rejected", () => {
  assert.equal(hostnameAllowed(null), false);
  assert.equal(hostnameAllowed(undefined), false);
  assert.equal(hostnameAllowed(""), false);
});
