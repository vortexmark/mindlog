"""Regression tests for the security fixes in SECURITY_AUDIT.md.  Run:  pytest -q"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MINDLOG_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("DATABASE_URL", None)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import security as sec  # noqa: E402
import store  # noqa: E402

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def fresh_limits():
    for lim in (sec.AUTH_PER_IP, sec.LOGIN_PER_USER, sec.ANALYZE_PER_IP):
        lim._hits.clear()
    yield


def register(name, pw="correct horse battery"):
    r = client.post("/api/register", json={"username": name, "passphrase": pw, "consent": True})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- F1 brute force
def test_login_locks_one_username_after_repeated_failures():
    register("amina")
    codes = [client.post("/api/login", json={"username": "amina", "passphrase": "wrong-guess"}).status_code
             for _ in range(sec.LOGIN_PER_USER.limit + 1)]
    assert codes[:-1] == [401] * sec.LOGIN_PER_USER.limit
    assert codes[-1] == 429


def test_username_lock_ignores_case():
    register("brian")
    for _ in range(sec.LOGIN_PER_USER.limit):
        client.post("/api/login", json={"username": "brian", "passphrase": "wrong-guess"})
    r = client.post("/api/login", json={"username": "BRIAN", "passphrase": "wrong-guess"})
    assert r.status_code == 429
    assert "Retry-After" in r.headers


def test_successful_login_clears_the_failure_count():
    register("chebet")
    for _ in range(sec.LOGIN_PER_USER.limit - 1):
        client.post("/api/login", json={"username": "chebet", "passphrase": "wrong-guess"})
    assert client.post("/api/login", json={"username": "chebet", "passphrase": "correct horse battery"}).status_code == 200
    assert client.post("/api/login", json={"username": "chebet", "passphrase": "wrong-guess"}).status_code == 401


def test_register_is_rate_limited_per_ip():
    codes = [client.post("/api/register", json={"username": f"spam{i}", "passphrase": "12345678", "consent": True}).status_code
             for i in range(sec.AUTH_PER_IP.limit + 1)]
    assert codes[-1] == 429


def test_analyze_is_rate_limited_per_ip():
    codes = [client.post("/api/analyze", json={"text": "hello there", "mood": 3}).status_code
             for _ in range(sec.ANALYZE_PER_IP.limit + 1)]
    assert codes[-1] == 429


def test_forged_forwarded_for_cannot_dodge_the_limiter(monkeypatch):
    monkeypatch.setattr(sec, "TRUST_PROXY", True)
    codes = [client.post("/api/analyze", json={"text": "hello there", "mood": 3},
                         headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"}).status_code
             for i in range(sec.ANALYZE_PER_IP.limit + 1)]
    assert codes[-1] == 429      # only the proxy-appended (rightmost) address counts


# ---------------------------------------------------------------- F2 headers
def test_security_headers_on_home_page():
    h = client.get("/").headers
    assert h["X-Frame-Options"] == "DENY"
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["Referrer-Policy"] == "no-referrer"
    csp = h["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "'sha256-" in csp and "script-src 'self' 'unsafe-inline'" not in csp


def test_csp_hash_matches_the_inline_script():
    with open(os.path.join(main.HERE, "static", "index.html"), encoding="utf-8") as f:
        html = f.read()
    for h in sec._script_hashes(html):
        assert h in main._CSP


def test_api_responses_are_not_cached():
    assert client.get("/api/health").headers["Cache-Control"] == "no-store"


def test_hsts_only_over_https():
    assert "Strict-Transport-Security" not in client.get("/").headers
    assert "Strict-Transport-Security" in client.get("/", headers={"X-Forwarded-Proto": "https"}).headers


# ---------------------------------------------------------------- F3 / F4 / F6
def test_delete_account_rejects_oversized_passphrase():
    token = register("dalia")
    r = client.request("DELETE", "/api/account", json={"passphrase": "x" * 10_000}, headers=auth(token))
    assert r.status_code == 422


def test_expired_sessions_are_purged_on_login():
    store._sessions["stale"] = {"user_id": 0, "key": b"k" * 32, "expires": 0}
    register("eli")
    assert "stale" not in store._sessions


def test_demo_without_data_file_is_404_not_500():
    token = register("faith")
    if os.path.exists(os.path.join(main.HERE, "demo_entries.csv")):
        pytest.skip("demo data present on this checkout")
    assert client.post("/api/demo", headers=auth(token)).status_code == 404


# ---------------------------------------------------------------- existing protections stay in place
def test_users_cannot_read_each_others_entries():
    a, b = register("gitau"), register("halima")
    eid = client.post("/api/entries", json={"text": "my private note", "mood": 3}, headers=auth(a)).json()["id"]
    assert client.post(f"/api/entries/{eid}/correct", json={"emotion": "joy"}, headers=auth(b)).status_code == 404
    assert all(e["id"] != eid for e in client.get("/api/entries", headers=auth(b)).json())


def test_entries_are_encrypted_at_rest():
    token = register("imani")
    client.post("/api/entries", json={"text": "a very secret sentence", "mood": 2}, headers=auth(token))
    with store.db() as con:
        blobs = [bytes(r["blob"]) for r in con.execute("SELECT blob FROM entries").fetchall()]
    assert blobs and all(b"secret sentence" not in b for b in blobs)


def test_endpoints_need_a_valid_token():
    for method, path in [("GET", "/api/entries"), ("GET", "/api/export"), ("GET", "/api/dashboard")]:
        assert client.request(method, path, headers=auth("forged-token")).status_code == 401
