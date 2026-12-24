"""Security hardening for MindLog: rate limiting and HTTP security headers.

Added after the security audit (see SECURITY_AUDIT.md). Everything here is in-memory and
dependency-free, which fits a single-instance deployment such as one Render web service.
If MindLog is ever run with several workers or instances, move the limiter to a shared store (e.g. Redis).
"""
import base64
import hashlib
import os
import re
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


# ------------------------------------------------------------------ rate limiting
class RateLimiter:
    """Sliding-window limiter: at most `limit` hits per `window` seconds for each key."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> float:
        """Records a hit. Returns 0 if allowed, otherwise the seconds to wait before retrying."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return max(1.0, q[0] + self.window - now)
            q.append(now)
            if len(self._hits) > 50_000:      # keep memory bounded under a flood of distinct keys
                self._sweep(now)
            return 0.0

    def reset(self, key: str):
        with self._lock:
            self._hits.pop(key, None)

    def _sweep(self, now: float):
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window]:
            del self._hits[k]


# Per client IP: generous enough for a class demo on one campus Wi-Fi, tight enough to stop scripts.
AUTH_PER_IP = RateLimiter(limit=20, window=300)          # login / register / delete-account attempts
LOGIN_PER_USER = RateLimiter(limit=8, window=900)        # failed logins against one username, from anywhere
ANALYZE_PER_IP = RateLimiter(limit=60, window=60)        # stateless model calls


# Behind a hosting proxy (Render), every request arrives from the proxy, so the real client is read from
# X-Forwarded-For. Only the RIGHTMOST entry is used: it is the one the proxy itself appended, while entries
# to its left are whatever the client sent and can be forged to dodge the limiter.
TRUST_PROXY = os.environ.get("MINDLOG_TRUST_PROXY", "1" if os.environ.get("RENDER") else "0") == "1"


def client_ip(request: Request) -> str:
    if TRUST_PROXY:
        xff = request.headers.get("x-forwarded-for", "")
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            return hops[-1]
    return request.client.host if request.client else "unknown"


def enforce(limiter: RateLimiter, key: str):
    wait = limiter.hit(key)
    if wait:
        raise HTTPException(429, "Too many attempts. Please wait a few minutes and try again.",
                            headers={"Retry-After": str(int(wait) + 1)})


# ------------------------------------------------------------------ security headers
def _script_hashes(html: str):
    """CSP hashes for every inline <script> block, so no 'unsafe-inline' is needed for scripts."""
    out = []
    for body in re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S | re.I):
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        out.append("'sha256-" + base64.b64encode(digest).decode() + "'")
    return out


def build_csp(index_html: str) -> str:
    scripts = " ".join(_script_hashes(index_html)) or "'none'"
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' {scripts}",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def security_headers(csp: str, https: bool) -> dict:
    headers = {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if https:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers
