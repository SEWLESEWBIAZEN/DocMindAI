# DocuMind Sign — 04. Test results (milestone M1)

- Date: 2026-12-03
- Code: branch `ccr-ac2d5c32-hw6qxt`, commit `631cfb4` (M1.7) on top of `2fbb3d1` (M1.6).
- Environment: the development stack (`docker compose`: PostgreSQL 16.16 with pgvector, Redis,
  MinIO, Mailpit, Azurite), Python 3.12.3 with pytest 9.2.0, Playwright 1.63.0 with Chromium.
- Only what was actually run is recorded here. CI/CD is out of scope; nothing below ran on CI.
- **Email delivery: Mailpit only. Production email delivery is NOT VERIFIED.**

## 1. Full regression

| Suite | Command | Result |
|---|---|---|
| Backend lint and format | `uv run ruff check src tests`, `uv run ruff format --check src tests` | clean |
| Backend types | `uv run mypy src` | no issues in 275 source files |
| Backend unit | `uv run pytest -q` | **627 passed**, 352 deselected (integration) |
| Backend integration (real PostgreSQL, Redis, MinIO, Azurite) | `uv run pytest -q -m integration` | **335 passed**, 1 skipped (`test_openai_end_to_end_live.py`: needs `OPENAI_API_KEY`), 643 deselected, in 12 min 39 s |
| Frontend lint | `npm run lint` (`oxlint --deny-warnings`) | clean (exit 0) |
| Frontend types | `npx tsc -b` | clean |
| Frontend unit | `npx vitest run` | **121 passed** (20 files) |
| Frontend production build | `npm run build` | built |
| Browser end to end, dev stack, desktop project, all 23 specs | `E2E_BASE_URL=http://localhost:5174 npx playwright test --project=desktop --trace off` | **32 of 33 passed** in 6.9 min; the 33rd (passkeys) passed on re-run against port 5173 — see §4 |

## 2. DocuMind Sign tests

| Area | Tests | Result |
|---|---|---|
| Domain: every state pair, terminal states, recipient path, sequential and parallel turns, coordinates for 0/90/180/270° | `tests/unit/test_signing_domain.py` | passed (in the unit run) |
| PDF engine: snapshot geometry, encrypted and unreadable PDFs refused, signed PDFs need confirmation, forms flattened, active content removed, stamps upright at all rotations, text limits, image re-encoding, certificate | `tests/unit/test_signing_pdf.py` | passed (in the unit run) |
| Schema: append-only events, no cross-workspace rows, fields tied to their own agreement's recipients | `test_signing_schema.py` | 3 (in the integration run) |
| API: sequential flow to the signed document, parallel decline, void, recipient scope, visibility (C4) and plan gate (C2) with in-app signing (C3), clean snapshot, export and organization deletion (C1), expiry sweep, failed finalization retried | `test_signing_api.py` | 9 (in the integration run) |
| Portal isolation (new in M1.7) | `test_signing_isolation.py` | **7 passed** |
| Concurrency (new in M1.7) | `test_signing_concurrency.py` | **2 passed**; the two-signers test passed 5 times in a row |
| Tenant sweep with an agreement in the victim workspace (extended in M1.7) | `test_tenant_isolation_sweep.py` | **4 passed** |
| Evidence files are never orphans; they move with a workspace migration | `test_orphaned_objects.py`, `test_signing_evidence_moves_with_the_workspace` | in the integration run |
| Frontend helpers and page geometry | `src/features/sign/**/*.test.ts` | **24 passed** |
| Browser: prepare, send, sign by email link on a phone in dark mode, sign in the app with a 2FA step-up, download; a bad link shows one generic message. axe (WCAG 2.2 AA tags) on every Sign page and the portal | `e2e/sign.spec.ts` | **2 passed** (in the full run, and separately) |

### Portal isolation in detail (`test_signing_isolation.py`)

| Test | Checks |
|---|---|
| `test_links_are_stored_as_hashes_and_stop_at_their_expiry` | Only SHA-256 digests stored; an expired link gets `403 invalid_or_expired_link` |
| `test_a_portal_session_ends_at_its_expiry` | An expired session is refused |
| `test_the_session_cookie_is_http_only_strict_and_scoped_to_the_portal` | `HttpOnly`, `SameSite=Strict`, `Path=/api/v1/sign`; no token in the body; after leaving, the old cookie is refused |
| `test_a_session_reaches_nothing_outside_its_own_agreement` | Fields of another agreement in the same workspace, of another workspace, and unknown ids all give 404; the other agreement is unchanged |
| `test_after_finishing_a_link_can_view_and_download_but_change_nothing` | Finishing again is idempotent; editing and declining give 409; the link opens read-only |
| `test_link_exchange_is_rate_limited_per_token_and_per_address` | 4th attempt with one token gets 429; many tokens from one address hit the per-address limit |
| `test_portal_errors_do_not_reveal_whether_a_link_ever_existed` | Never-issued, malformed, tampered and voided links get the same answer |

## 3. Production Content Security Policy

`frontend/dist` was built and served locally with the production CSP from
`deploy/production/nginx/documind.conf.template`, **without `upgrade-insecure-requests`**
(the local server is plain HTTP). `e2e/sign.spec.ts` fails on any console message about a
Content Security Policy violation.

| Command | Result |
|---|---|
| `E2E_BASE_URL=http://localhost:5175 npx playwright test e2e/sign.spec.ts --project=desktop --trace off` | **2 passed**, no CSP violations (PDF.js rendering, worker, fonts and cMaps, signature canvas, portal) |

The temporary preview configuration was deleted after the run. **Not run on the HTTPS smoke
stack.**

## 4. Failures and how they were resolved

| Failure | Cause | Resolution |
|---|---|---|
| `passkeys.spec.ts` failed in the full run against port 5174 (`This passkey request expired`) | Test set-up: passkeys accept only the origin in `PUBLIC_APP_URL` (`http://localhost:5173`). The first registration was rejected for its origin; the client's retry then found the single-use challenge already used | Re-run against port 5173: **1 passed**. No code change |
| Found while writing the isolation tests: `DELETE /api/v1/sign/session` didn't revoke the session on the server | Product bug | Fixed in `631cfb4` (`end_portal_session`); covered by the cookie test |

## 5. Not run

- Production email delivery (**NOT VERIFIED**), the HTTPS smoke stack, CI.
- The mobile Playwright project (the Sign spec uses its own phone-sized context for the portal).
- Sign on a dedicated or external data plane; Redis down during signing; a worker killed
  mid-finalization; field placement on rotated pages in the browser; the §17.7 scenario (M4).
- Screen readers (axe only).
