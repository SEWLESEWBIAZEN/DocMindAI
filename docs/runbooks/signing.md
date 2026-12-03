# Runbook: DocuMind Sign

Operational procedures for DocuMind Sign (ADR 0041, `docs/documind-sign/02-technical-design.md`
§14). Everything below describes behaviour that exists in the code today; nothing here has been
exercised on a production deployment yet.

## How background work runs

One Celery beat entry, `signing-sweep`, runs every `SIGNING_SWEEP_INTERVAL_SECONDS` (default
120 s) on every data plane except those with processing mode `customer` (Sign is unavailable
there). Each run:

| Step | What it does |
|---|---|
| Emails | Sends notification rows that are `pending` and due. A failed send backs off (`60 s × 2^attempts`); after `SIGNING_NOTIFICATION_MAX_ATTEMPTS` (5) the row becomes `failed` and a `notification.failed` event is recorded |
| Finalizations | Re-dispatches agreements in `finalizing` whose lease (`SIGNING_FINALIZE_LEASE_SECONDS`, 600 s) has expired or was never taken |
| Expiry | Moves overdue `sent`/`partially_signed` agreements to `expired` and revokes their links |

A failure on one data plane is logged (`signing sweep failed for a data plane`, with the plane
key) and the sweep carries on with the others.

## Finalization is stuck

Symptom: an agreement stays in `finalizing` (**Completing…** in the app) for longer than a few
minutes.

1. Check the worker and beat are running and that the `signing-sweep` task appears in the worker
   log every two minutes.
2. A worker that died mid-run holds a lease for up to 10 minutes; the next sweep after that
   re-dispatches. Wait one lease period before acting.
3. If the workspace is mid-migration, the portal and API answer `503 migration_in_progress` and
   finalization waits for the migration to finish.
4. Duplicate runs are safe: the agreement row lock and the unique final-file constraint make a
   second run a no-op (`test_a_finalization_delivered_twice_produces_one_signed_copy`).

## Finalization failed

Symptom: the agreement shows **Needs attention** (`finalization_failed`); the history has a
`finalization.failed` event. This happens after `SIGNING_FINALIZE_MAX_ATTEMPTS` (5) failures.

1. Find the cause in the worker log for that agreement id. Typical causes: the workspace storage
   is unreachable, or the snapshot object is missing.
2. Fix the cause (restore storage access, or restore the snapshot object from backup).
3. A workspace admin clicks **Retry completing** on the agreement page, or calls
   `POST /api/v1/workspaces/{workspace_id}/agreements/{agreement_id}/finalize`. The agreement
   returns to `finalizing` and the next worker run completes it
   (`test_failed_finalization_can_be_retried`).
4. Files written by failed attempts are found by `documind-manage orphans` and removed with
   `--delete`. Agreement evidence (snapshot, signatures, final PDF, certificate) is never
   reported as an orphan (`test_signing_evidence_is_never_an_orphan`).

## Notifications failed

Symptom: a recipient says they never got the email; the recipient row shows the email as not
sent, or the history has `notification.failed`.

1. Check SMTP: the same sender delivers every DocuMind email, so `incident-response.md` applies.
   Production delivery of Sign emails has **not been verified**; only Mailpit has been used.
2. While SMTP is down, rows stay `pending` and are retried with back-off. Nothing needs to be done
   once SMTP is back unless a row has reached the attempt limit.
3. For a row that reached `failed`, the sender uses the resend button on the recipient
   ("Send the invitation to … again") (rate limited to
   `RATE_LIMIT_SIGNING_RESEND_PER_RECIPIENT` per hour). Resending issues a new link and revokes
   the old one.

## Integrity check failed

Symptom: **Check integrity** on the agreement page reports a problem, or
`POST …/agreements/{agreement_id}/verify` returns `ok: false`.

The check recomputes SHA-256 of every agreement file in storage and compares it with the hash
recorded when the file was written, and re-walks the event hash chain.

1. Treat it as a security incident until shown otherwise (`incident-response.md`). Do not
   modify the agreement or its files.
2. A file with `actual: null` is missing from storage: check the storage provider, recent
   migrations and backups. A different hash means the object was changed after it was written.
3. A broken chain means an event row was altered or removed. The event table refuses `UPDATE`
   and `DELETE` through a trigger, so this needs direct database access: check database audit
   logs.
4. Restore the affected object or rows from the most recent backup taken after the agreement
   completed and run the check again.

## Link problems reported by a recipient

Every invalid, expired, revoked or already-used link gives the same message
(`invalid_or_expired_link`) by design, so the portal cannot tell a recipient why. From the
agreement page the sender can see whether the agreement is still open and use the resend button,
which
issues a fresh link. Links last `SIGNING_LINK_TTL_DAYS` (30); a portal session lasts
`SIGNING_SESSION_MINUTES` (120) and ends when the recipient leaves.
