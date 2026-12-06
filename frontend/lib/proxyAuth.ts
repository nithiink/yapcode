import { NextRequest, NextResponse } from "next/server";

// Forward the browser-presented shared-secret token to the backend.
//
// The Next /api/* routes run server-side and proxy to the FastAPI backend. They
// hold NO secret of their own — they simply pass through whatever token the
// browser presented (X-VC-Token / Authorization). The backend validates the
// token (and, for browser-direct transports, the Origin). No-op on localhost,
// where no token is presented and the backend trusts loopback.
//
// NOTE: we deliberately do NOT forward the browser Origin here. Node/undici
// treats `Origin` as a forbidden request header and may silently drop it, so a
// "forward the Origin and let the backend allowlist judge it" scheme could fail
// open. Cross-origin (CSRF) requests are instead rejected up front by
// blockCrossSite() below — at the proxy, which is the boundary the browser
// actually reaches.
export function forwardAuth(
  req: NextRequest,
  base: Record<string, string> = {},
): Record<string, string> {
  const headers = { ...base };
  const xt = req.headers.get("x-vc-token");
  if (xt) headers["X-VC-Token"] = xt;
  const auth = req.headers.get("authorization");
  if (auth) headers["Authorization"] = auth;
  return headers;
}

// --- Cross-site (CSRF) defense ----------------------------------------------
//
// The /api/* routes are an open same-origin proxy into a backend that turns
// requests into real command execution. The legitimate frontend ALWAYS calls
// them same-origin (a relative `fetch("/api/...")` from the app's own page), so
// any request the browser labels cross-site is hostile — a drive-by CSRF from
// another page open in the user's browser. We must reject those HERE, at the
// proxy, because the backend can't: the proxy hop drops the browser Origin, so
// the backend's own Origin allowlist never sees it for proxied requests (that
// allowlist still guards the browser-DIRECT WS terminal / SSE / debug paths,
// which the browser hits at :8000 without a proxy in between).
//
// Why this is reliable: `Sec-Fetch-Site` is set by the browser and cannot be
// forged or removed by page JS, so any value other than same-origin is proof
// the request did not originate from our own page. For the rare client
// that omits it we fall back to comparing the Origin's host to the request Host
// (a cross-site POST always carries an Origin). Non-browser callers (curl,
// native apps) send neither signal and are NOT a CSRF vector — they carry no
// ambient credentials — so they pass here and are left to the backend's own
// token/loopback auth.
//
// DNS-rebinding defense: the same-origin signals above are satisfied by a
// rebinding attacker. A page served from `http://attacker.com:3000` whose DNS is
// then rebound to 127.0.0.1 can `fetch("http://attacker.com:3000/api/...")` —
// that request is genuinely same-origin (page and request host are both
// `attacker.com:3000`), so `Sec-Fetch-Site` is `same-origin` and
// `Origin.host === Host`, yet it lands on the victim's loopback proxy. The
// browser-sent `Host` header still carries the attacker's PUBLIC name, so we pin
// `Host` to the names the app is actually reached by: loopback and the
// private-LAN ranges (mirroring the backend's own origin allowlist and
// next.config's allowedDevOrigins), plus any operator-configured
// `VC_ALLOWED_HOSTS`. A rebound public name is refused even when the same-origin
// signals pass.
function hostAllowed(hostHeader: string | null): boolean {
  if (!hostHeader) return false; // no Host -> can't vouch for it; treat as hostile
  const raw = hostHeader.trim().toLowerCase();
  // Strip the port, handling IPv6 literals in brackets (e.g. "[::1]:3000").
  const hostname = raw.startsWith("[")
    ? raw.slice(1, raw.indexOf("]") > 0 ? raw.indexOf("]") : raw.length)
    : raw.split(":")[0];
  if (!hostname) return false;
  // Loopback.
  if (hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1")
    return true;
  if (hostname.endsWith(".localhost")) return true;
  // Loopback and private-LAN IPv4 literals (RFC 1918) — a rebinding attacker
  // uses a public NAME, so allowing private IP literals broadly is safe here and
  // keeps network (phone-on-LAN) mode working.
  if (/^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(hostname)) return true;
  if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(hostname)) return true;
  if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(hostname)) return true;
  if (/^172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}$/.test(hostname)) return true;
  // Operator-configured extra hosts (comma-separated; hostname or host:port),
  // the proxy-side parallel of the backend's VC_ALLOWED_ORIGINS.
  const extra = (process.env.VC_ALLOWED_HOSTS || "")
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  for (const e of extra) {
    const eHost = e.startsWith("[")
      ? e.slice(1, e.indexOf("]") > 0 ? e.indexOf("]") : e.length)
      : e.split(":")[0];
    if (e === raw || eHost === hostname) return true;
  }
  return false;
}

export function isCrossSiteRequest(req: NextRequest): boolean {
  // DNS-rebinding defense first: a rebound public hostname yields a same-origin
  // Sec-Fetch-Site yet carries a non-local Host, so pin Host before trusting any
  // browser-set same-origin signal below.
  if (!hostAllowed(req.headers.get("host"))) return true;
  const site = req.headers.get("sec-fetch-site");
  if (site) {
    // The legitimate frontend ALWAYS calls these routes same-origin (a relative
    // `fetch("/api/...")` from the app's own page), so only same-origin is ours.
    // Accept nothing else: `same-site` would trust any other origin on the same
    // host (e.g. a different localhost/LAN port), which could drive the
    // command-executing proxy via CSRF. `cross-site` / `none` are likewise not
    // from our page.
    return site !== "same-origin";
  }
  const origin = req.headers.get("origin");
  if (origin) {
    try {
      return new URL(origin).host !== req.headers.get("host");
    } catch {
      return true; // unparseable Origin -> treat as hostile
    }
  }
  return false; // no browser-origin signals -> not a cross-site browser request
}

// Returns a 403 response if the request is cross-site, else null. Call at the
// top of every /api/* route handler before doing any work or forwarding.
export function blockCrossSite(req: NextRequest): NextResponse | null {
  if (isCrossSiteRequest(req)) {
    return NextResponse.json(
      { error: "cross-site request blocked" },
      { status: 403 },
    );
  }
  return null;
}
