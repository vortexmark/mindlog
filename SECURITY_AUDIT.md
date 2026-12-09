# MindLog security audit

**Version audited:** 2.1.0 (public repo `vortexmark/mindlog`, commit `b2448e0`)
**Date:** December 2026
**Author:** Mark Njuguna Wambugu
**Result:** 4 issues fixed in this release (2.1.1), 3 lower-risk items documented as accepted risks, 4 recommendations for before real users.

MindLog stores students' journal entries about stress and mood. That is sensitive data, so the bar is higher than for a typical class project. The goal of this audit was to find what an attacker could realistically do, fix what can be fixed in code, and put automated checks in place so new problems are caught on every push.

---

## 1. Method

| Step | Tool / technique |
|---|---|
| Architecture review and threat model | STRIDE, per component (section 2) |
| Manual code review | `main.py`, `store.py`, `mindlog_core.py`, `reflections.py`, `static/index.html` |
| Static analysis (SAST) | Bandit 1.9; Semgrep (`p/python`, `p/fastapi`, `p/secrets`) runs in CI |
| Dependency scan | pip-audit against the OSV database: **no known vulnerabilities** |
| Dynamic testing | FastAPI `TestClient`: brute-force loops, header inspection, cross-account access, oversized input |
| Regression tests | `tests/test_security.py`: 16 tests, run in CI on every push |

---

## 2. Threat model (STRIDE)

**Assets:** journal text and moods (most sensitive), passphrases, session tokens, the per-user AES key, and the research-corrections table.
**Trust boundaries:** browser ↔ API (internet), API ↔ database (Neon/SQLite), API process memory (holds the keys).

| Threat | Where | What could happen | Existing control | Gap → fix |
|---|---|---|---|---|
| **S**poofing | `/api/login` | Password guessing against a student's account | scrypt (slow hash), constant-time compare, same work for unknown users | **No attempt limit (F1)** → rate limits added |
| **T**ampering | Database | Someone with DB access edits or swaps entries | AES-GCM with user-and-timestamp AAD; a swapped or edited blob fails to decrypt | None |
| **R**epudiation | Corrections | User denies sharing a correction | `consent_at` and `research_consent` recorded | Accepted (A3) |
| **I**nformation disclosure | Database leak | Attacker dumps Neon | Entries are ciphertext; the key comes from the passphrase and is never stored | None. The corrections table is plaintext *by design and with consent* (A2) |
| **I**nformation disclosure | Browser | XSS steals the session token from `sessionStorage` | UI builds the DOM with `textContent`, never `innerHTML` | **No CSP or headers (F2)** → added as defence in depth |
| **I**nformation disclosure | Caches / clickjacking | Journal JSON cached by a proxy; UI framed by a hostile site | — | **(F2)** `no-store`, `frame-ancestors 'none'`, `X-Frame-Options` |
| **D**enial of service | Login, register, delete account | scrypt uses about 16 MB and real CPU per call; a loop exhausts a small Render instance | — | **(F1, F3)** rate limits plus a bounded passphrase length |
| **D**enial of service | `/api/analyze` | Unauthenticated ML inference in a loop | 5,000-character input cap | **(F1)** per-IP limit |
| **D**enial of service | Session table | Expired sessions (each holding an AES key) never freed | Expiry checked on use | **(F4)** purge on login |
| **E**levation of privilege | Entry endpoints | Read or edit another user's entry by ID | Every query is scoped `AND user_id=?` and decrypts with the caller's key | None. Verified by test |

---

## 3. Findings and fixes

| ID | Severity | Finding | Fix | Test |
|---|---|---|---|---|
| **F1** | High | **No rate limiting.** 12 wrong passwords in a row all returned 401, so unlimited online guessing was possible, and every guess burned a scrypt computation. `/api/register` and `/api/analyze` could also be looped. | `security.py`: sliding-window limiter. 20 auth attempts per 5 min per IP; 8 attempts per 15 min **per username** (stops a botnet spreading guesses over many IPs; resets on success); 60 analyses per minute per IP. Returns `429` with `Retry-After`. | `test_login_locks_one_username…`, `test_register_is_rate_limited…`, `test_analyze_is_rate_limited…` |
| **F1b** | Medium | Behind Render's proxy every request looks like it comes from the proxy, and the obvious fix (trust `X-Forwarded-For`) lets an attacker forge their IP. | The limiter uses only the **rightmost** `X-Forwarded-For` hop, the one the proxy appended. It is enabled automatically on Render (`RENDER` env var) or with `MINDLOG_TRUST_PROXY=1`. | `test_forged_forwarded_for_cannot_dodge_the_limiter` |
| **F2** | Medium | **No security headers:** no CSP, `X-Frame-Options`, `nosniff`, HSTS or `Referrer-Policy`, and API responses could be cached. | Middleware adds them all. The CSP uses a **SHA-256 hash of the inline script**, computed at startup, so scripts need no `'unsafe-inline'`. HSTS is sent only over HTTPS. `/api/*` responses get `Cache-Control: no-store`. | `test_security_headers…`, `test_csp_hash…`, `test_hsts_only_over_https`, `test_api_responses_are_not_cached` |
| **F3** | Medium | `DELETE /api/account` accepted a passphrase of **any length** and ran scrypt on it (the other endpoints cap it at 200). | `max_length=200` on the model. | `test_delete_account_rejects_oversized_passphrase` |
| **F4** | Low | Expired sessions stayed in memory (with their AES keys) until the same token was used again. | `_purge_expired()` on each login. | `test_expired_sessions_are_purged_on_login` |
| **F5** | Low | Swagger `/docs` and `/openapi.json` are public in production and list every endpoint. | Off by default on Render; `MINDLOG_DOCS=1` turns them back on. | — |
| **F6** | Low | `POST /api/demo` crashed with a 500 because `demo_entries.csv` is not in the repo, and it opened the file without closing it. | Returns 404 with a clear message; uses `with open(...)`. | `test_demo_without_data_file_is_404_not_500` |

**False positives reviewed:** Bandit reports 18 × B608 (SQL injection) in `store.py`. They are not exploitable: the f-strings only insert the driver placeholder (`?` or `%s`) and fixed table names, and every user value is a bound parameter. B608 is skipped in CI with this justification written in the workflow.

---

## 4. Accepted risks

- **A1: Sessions live in process memory.** This is good for privacy (keys vanish on restart) but means one instance and one worker only. Scaling out would need a shared session store, and the encryption-key design would need rethinking.
- **A2: Research corrections are stored readable.** This is by design: only for users who opted in, and deleted when they withdraw consent. The privacy page should say this plainly.
- **A3: Usernames can be enumerated** through the register endpoint's `409 username taken`. This is low impact (no email addresses) and is now rate limited.

---

## 5. Recommendations before real users

1. **Kenya Data Protection Act 2019.** Mental-health journaling is health data, which the Act treats as *sensitive personal data*. Before launch: do a Data Protection Impact Assessment, check registration with the Office of the Data Protection Commissioner (ODPC), and write a breach-response plan (the Act requires notifying the ODPC within 72 hours of becoming aware of a breach). Confirm the details with the ODPC or SPU's legal office.
2. **Passphrase reset is impossible by design.** A forgotten passphrase means lost entries, because the key comes from it. Tell users this clearly at sign-up.
3. **Self-host the fonts.** Google Fonts sends every visitor's IP address to Google. Serving the font files from `/static` removes that and tightens the CSP.
4. **Counsellor review of the crisis rules** (already on the to-do list). This is a safety control, not just content.

---

## 6. Continuous checks

`.github/workflows/security.yml` runs on every push, every pull request and weekly:

- **tests:** the 16 security regression tests
- **sast:** Bandit and Semgrep (fails the build on findings)
- **dependencies:** pip-audit (fails on any known CVE; the weekly run catches newly published ones)
