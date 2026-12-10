// Host-header allowlist for the /api/* proxy — a DNS-rebinding defense.
//
// This is deliberately framework-free (no `next/server` import) so the security
// logic is unit-testable with `node --test` (see proxyAuth.test.ts); proxyAuth
// wraps it in isAllowedHost(req).
//
// Why a Host allowlist: the /api/* CSRF guard (isCrossSiteRequest) relies on
// Sec-Fetch-Site / Origin, which a DNS-rebinding attacker defeats — once the
// attacker's domain (served on the same port) rebinds to the loopback/LAN
// address the app listens on, requests are genuinely same-origin and those
// signals say "ours". The Host header still carries the name the browser
// connected to (the attacker's domain), so validating it against the hosts this
// app is actually served on breaks the attack. The default set mirrors the
// backend's ALLOWED_ORIGIN_REGEX (loopback + RFC1918 private ranges — all the
// documented run modes use). Extend with VC_ALLOWED_PROXY_HOSTS (comma-separated
// host or host:port values) for a custom deployment.
const DEFAULT_ALLOWED_HOST_RE =
  /^(localhost|127\.0\.0\.1|\[::1\]|::1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})$/;

const EXTRA_ALLOWED_HOSTS = new Set(
  (process.env.VC_ALLOWED_PROXY_HOSTS || "")
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter(Boolean),
);

// Whether a raw Host header value names a host this app is legitimately served
// on. An absent Host (required by HTTP/1.1) is treated as not allowed.
export function hostnameAllowed(host: string | null | undefined): boolean {
  if (!host) return false;
  const lower = host.toLowerCase();
  // Strip the port for the default range check; keep the full host:port form so
  // an operator can pin an exact value via the env allowlist.
  const hostname = lower.replace(/:\d+$/, "");
  if (DEFAULT_ALLOWED_HOST_RE.test(hostname)) return true;
  return EXTRA_ALLOWED_HOSTS.has(lower) || EXTRA_ALLOWED_HOSTS.has(hostname);
}
