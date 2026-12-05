# Configuration reference

All backend configuration is read from environment variables by
`backend/src/documind/core/config.py` (pydantic-settings). Names are
case-insensitive. In native development the backend also reads `../.env`
(repository root) and then `backend/.env`, with the latter taking precedence.
Real environment variables always win over `.env` files.

Required variables have no default; the backend refuses to start without them.

## Backend application

| Variable                         | Required | Default        | Description                                                                 |
| -------------------------------- | -------- | -------------- | --------------------------------------------------------------------------- |
| `ENVIRONMENT`                    |          | `development`  | `development`, `test` or `production`.                                       |
| `APP_NAME`                       |          | `DocuMind AI`  | Display name in health output and OpenAPI.                                  |
| `LOG_LEVEL`                      |          | `INFO`         | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`.                             |
| `LOG_FORMAT`                     |          | `json`         | `json` (one object per line) or `console`.                                  |
| `API_DOCS_ENABLED`               |          | *(unset)*      | Force OpenAPI docs on/off. Unset means on, except in production.             |
| `CORS_ALLOWED_ORIGINS`           |          | *(empty)*      | Comma-separated origins. Empty means no CORS middleware (same-origin only). `*` is rejected in production. |
| `HEALTH_CHECK_TIMEOUT_SECONDS`   |          | `3.0`          | Per-dependency timeout for readiness checks (max 30).                       |
| `AI_MODEL_CHECK_ON_STARTUP`      |          | `true`         | At API start, ask the AI providers in the background whether the configured models (`LLM_MODEL`, `EMBEDDING_MODEL`, vision and speech models) are available to the configured keys. Logged, and exported as `documind_ai_model_available`. Same check: `documind-manage ai check`. |

## PostgreSQL

| Variable                          | Required | Default | Description                                                     |
| --------------------------------- | -------- | ------- | --------------------------------------------------------------- |
| `DATABASE_URL`                    | yes      |         | Must use `postgresql+asyncpg://user:pass@host:port/db`.          |
| `DATABASE_POOL_SIZE`              |          | `10`    | Persistent connections per process.                             |
| `DATABASE_MAX_OVERFLOW`           |          | `10`    | Extra burst connections per process.                            |
| `DATABASE_POOL_TIMEOUT_SECONDS`   |          | `10`    | Wait time for a pooled connection.                              |
| `DATABASE_STATEMENT_TIMEOUT_SECONDS` |       | `30`    | PostgreSQL `statement_timeout` for **API** connections, on the control plane and on data planes. A cancelled statement answers `503 database_timeout`. `0` turns it off. Workers and `documind-manage` never use it: copies, backups and exports run long. |
| `DATABASE_ECHO`                   |          | `false` | Log all SQL (development debugging only).                       |

## Redis

| Variable                         | Required | Default | Description                                        |
| -------------------------------- | -------- | ------- | -------------------------------------------------- |
| `REDIS_URL`                      | yes      |         | `redis://[:password@]host:port/db` or `rediss://`. |
| `REDIS_SOCKET_TIMEOUT_SECONDS`   |          | `5.0`   | Connect and socket timeout.                        |

## Object storage (S3-compatible)

| Variable                        | Required | Default     | Description                                                       |
| ------------------------------- | -------- | ----------- | ----------------------------------------------------------------- |
| `S3_ENDPOINT_URL`               |          | *(AWS)*     | Set for MinIO or other S3-compatible services.                    |
| `S3_REGION`                     |          | `us-east-1` | Region; also used as the bucket location constraint.              |
| `S3_ACCESS_KEY_ID`              | yes      |             | Access key.                                                       |
| `S3_SECRET_ACCESS_KEY`          | yes      |             | Secret key.                                                       |
| `S3_BUCKET`                     | yes      |             | Private bucket for documents (lowercase DNS-style name, 3-63 chars). |
| `S3_FORCE_PATH_STYLE`           |          | `true`      | Path-style addressing (required by MinIO).                        |
| `S3_CONNECT_TIMEOUT_SECONDS`    |          | `5.0`       | boto3 connect timeout.                                            |
| `S3_READ_TIMEOUT_SECONDS`       |          | `30.0`      | boto3 read timeout.                                               |
| `S3_PUBLIC_ENDPOINT_URL`        |          | *(= `S3_ENDPOINT_URL`)* | Browser-reachable endpoint used **only** to sign download URLs (e.g. `http://localhost:9000` when the API reaches MinIO as `minio:9000`). |

## Documents

| Variable                  | Default    | Description                                                              |
| ------------------------- | ---------- | ------------------------------------------------------------------------ |
| `MAX_UPLOAD_BYTES`        | `52428800` | Largest accepted file (50 MiB). Request bodies above this + 1 MiB are cut off with 413. |
| `SIGNED_URL_TTL_SECONDS`  | `300`      | Lifetime of download URLs (30–3600).                                     |
| `MALWARE_SCANNER`         | `none`     | `none` or `clamav`. With `clamav`, uploads fail with 503 if clamd is unreachable. |
| `CLAMAV_HOST`             | `clamav`   | clamd host.                                                              |
| `CLAMAV_PORT`             | `3310`     | clamd TCP port.                                                          |
| `CLAMAV_TIMEOUT_SECONDS`  | `30`       | Scan timeout.                                                            |

## Authentication

| Variable                          | Required | Default            | Description                                                         |
| --------------------------------- | -------- | ------------------ | ------------------------------------------------------------------- |
| `JWT_SECRET_KEY`                  | yes      |                    | HS256 signing key for access tokens; at least 32 characters (use ≥ 48 random bytes). |
| `JWT_ISSUER`                      |          | `documind`         | `iss` claim.                                                        |
| `JWT_AUDIENCE`                    |          | `documind-api`     | `aud` claim.                                                        |
| `ACCESS_TOKEN_TTL_SECONDS`        |          | `900`              | Access token lifetime (60–3600).                                    |
| `REFRESH_TOKEN_TTL_DAYS`          |          | `14`               | Refresh token lifetime; slides on each rotation.                    |
| `REFRESH_COOKIE_NAME`             |          | `documind_refresh` | Name of the HttpOnly refresh cookie.                                |
| `AUTH_COOKIE_SECURE`              |          | `true`             | `Secure` cookie flag. Must be true in production; browsers accept it on `http://localhost`. |
| `EMAIL_VERIFICATION_TTL_HOURS`    |          | `24`               | Verification link lifetime.                                         |
| `PASSWORD_RESET_TTL_MINUTES`      |          | `30`               | Reset link lifetime.                                                |
| `EMAIL_CHANGE_TTL_HOURS`          |          | `24`               | Lifetime of the link that confirms a new email (ADR 0039).          |
| `DATA_EXPORT_TTL_DAYS`            |          | `7`                | How long a "download my data" archive stays available (ADR 0039).   |
| `DATA_EXPORT_MAX_FILE_BYTES`      |          | `2147483648`       | Personal-workspace files included in an export, in total (2 GiB). Larger files are listed, not copied. |
| `INVITATION_TTL_DAYS`             |          | `7`                | Invitation lifetime.                                                |
| `PASSWORD_HASH_TIME_COST`         |          | `3`                | Argon2id iterations.                                                |
| `PASSWORD_HASH_MEMORY_KIB`        |          | `65536`            | Argon2id memory (64 MiB).                                           |
| `PASSWORD_HASH_PARALLELISM`       |          | `4`                | Argon2id lanes.                                                     |
| `PUBLIC_APP_URL`                  |          | `http://localhost:5173` | Web app base URL used in email links. Must be `https://` in production. |

## Two-factor authentication

| Variable                          | Required | Default    | Description                                                              |
| --------------------------------- | -------- | ---------- | ------------------------------------------------------------------------ |
| `MFA_ENCRYPTION_KEY`              | yes      |            | 32 random bytes, base64url. Encrypts TOTP secrets (AES-256-GCM) and keys recovery-code hashes. Generate with `python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`. Placeholders are rejected in production. |
| `MFA_ENCRYPTION_KEYS_PREVIOUS`    |          | *(unset)*  | Retired 2FA keys, comma-separated, same format. Still accepted while `documind-manage mfa rewrap` moves secrets to the current key, and for recovery codes issued under them. See `runbooks/disaster-recovery.md` (key rotation). |
| `MFA_ISSUER`                      |          | `DocuMind` | Name shown in authenticator apps.                                        |
| `MFA_STEP_UP_TTL_SECONDS`         |          | `300`      | How long a 2FA check authorizes sensitive actions such as deleting documents (30–3600). |
| `MFA_SETUP_TTL_MINUTES`           |          | `15`       | Time allowed to confirm a started setup.                                 |
| `RATE_LIMIT_MFA_PER_USER`         |          | `5`        | 2FA attempts (setup, confirm, verify, disable, regenerate) per user per window. |
| `RATE_LIMIT_MFA_WINDOW_SECONDS`   |          | `300`      | Window for the above.                                                    |
| `MFA_LOGIN_CHALLENGE_SECONDS`     |          | `300`      | How long the password step stays valid while a 2FA user enters their code (ADR 0026). |
| `MFA_ENFORCEMENT_GRACE_DAYS`      |          | `14`       | Time members get to set up 2FA once a workspace requires it (paid plan or organization setting). |
| `MFA_EMAIL_CODE_MINUTES`          |          | `10`       | Lifetime of a one-time code sent by email, the fallback second factor (ADR 0027). |
| `RATE_LIMIT_MFA_EMAIL_PER_USER`   |          | `3`        | Email codes a user can request per window. |
| `RATE_LIMIT_MFA_EMAIL_WINDOW_SECONDS` |      | `900`      | Window for the above. |
| `WEBAUTHN_RP_ID`                  |          | host of `PUBLIC_APP_URL` | Passkey relying-party ID (ADR 0029). Changing it invalidates every registered passkey. |
| `WEBAUTHN_RP_NAME`                |          | `DocuMind` | Name shown by the browser's passkey prompt. |
| `WEBAUTHN_ORIGINS`                |          | origin of `PUBLIC_APP_URL` | Origins allowed to use passkeys (JSON list). Responses from any other origin are refused. |
| `MFA_RESET_DELAY_HOURS`           |          | `72`       | Waiting period between a support-approved 2FA reset and the reset itself (ADR 0030). |

## Document processing

| Variable                              | Default  | Description                                                         |
| ------------------------------------- | -------- | ------------------------------------------------------------------- |
| `CELERY_BROKER_URL`                   | *(= `REDIS_URL`)* | Celery broker.                                             |
| `PROCESSING_MAX_ATTEMPTS`             | `5`      | Attempts before a job is marked `dead` (dead letter).               |
| `PROCESSING_RETRY_BASE_SECONDS`       | `30`     | Backoff base; doubles each attempt (±20 % jitter, capped at 1 h).   |
| `PROCESSING_LEASE_SECONDS`            | `1800`   | A running job whose lease expires is re-queued by the sweeper. Also bounds task time limits. |
| `PROCESSING_DISPATCH_GRACE_SECONDS`   | `60`     | Queued jobs not picked up within this time are re-dispatched.       |
| `PROCESSING_SWEEP_INTERVAL_SECONDS`   | `30`     | How often Celery beat runs the sweeper.                             |
| `MAX_DOCUMENT_PAGES`                  | `2000`   | PDFs with more pages fail permanently.                              |
| `CHUNK_MAX_TOKENS`                    | `500`    | Chunk budget (estimated tokens).                                    |
| `CHUNK_OVERLAP_TOKENS`                | `60`     | Overlap of whole sentences between consecutive chunks (< half the budget). |
| `CHUNK_RESPECT_PAGES`                 | `true`   | Never let a chunk span pages, so citations name exact pages.        |
| `OCR_ENABLED`                         | `true`   | OCR pages without a usable text layer (needs Tesseract language data). |
| `OCR_LANGUAGES`                       | `eng`    | Tesseract languages, e.g. `eng+deu` (install matching `tesseract-ocr-*` packages). |
| `OCR_DPI`                             | `300`    | Rendering resolution for OCR.                                       |

## Embeddings

| Variable                     | Default                   | Description                                                   |
| ---------------------------- | ------------------------- | ------------------------------------------------------------- |
| `EMBEDDING_PROVIDER`         | `openai`                  | `openai`, or `local` (deterministic, offline; development and tests only; rejected in production). |
| `OPENAI_API_KEY`             | *(none)*                  | Required when the provider is `openai`.                        |
| `OPENAI_BASE_URL`            | *(OpenAI)*                | Optional compatible endpoint (e.g. Azure OpenAI gateway).      |
| `EMBEDDING_MODEL`            | `text-embedding-3-small`  | Changing it: run `documind-manage reindex`, or use "Re-index all" on the Documents page. Until then, older documents show "Needs re-indexing" and answers say they were left out (ADR 0031). |
| `EMBEDDING_DIMENSIONS`       | `1536`                    | Must match the vector column (migration `0005`).               |
| `EMBEDDING_BATCH_SIZE`       | `64`                      | Inputs per request (also bounded by a token budget).           |
| `EMBEDDING_MAX_RETRIES`      | `5`                       | SDK retries for 429/5xx/connection errors (honours `Retry-After`). |
| `EMBEDDING_TIMEOUT_SECONDS`  | `60`                      | Per-request timeout.                                          |

## Answer generation (LLM)

| Variable                  | Default         | Description                                                   |
| ------------------------- | --------------- | ------------------------------------------------------------- |
| `LLM_PROVIDER`            | `openai`        | `openai`, `anthropic` (Claude), or `local` (offline extractive stand-in; development and tests only; rejected in production). |
| `LLM_MODEL`               | `gpt-5.4-mini`  | Chat model for answers, e.g. `claude-opus-5-5` with `anthropic`. |
| `LLM_TEMPERATURE`         | *(unset)*       | OpenAI only, sent only when set. Current Claude models don't accept sampling parameters, so it's ignored with `anthropic`. |
| `LLM_MAX_OUTPUT_TOKENS`   | `2500`          | Upper bound for an answer (`max_completion_tokens`).          |
| `LLM_TIMEOUT_SECONDS`     | `60`            | Per-request timeout.                                          |
| `LLM_MAX_RETRIES`         | `2`             | SDK retries for 429/5xx/connection errors.                    |

**Claude** (`LLM_PROVIDER=anthropic`) uses the official Anthropic SDK. Embeddings, figure descriptions
and voice stay on OpenAI, because Anthropic has no embeddings or speech API. Set
`EMBEDDING_PROVIDER=openai`, and when figure descriptions are on, set `VISION_MODEL` to an OpenAI
model.

| Variable | Default | Description |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | *(required)* | Sent as `Authorization: Bearer`, with `anthropic-version: 2026-10-21` (SDK 2.x). |
| `ANTHROPIC_BASE_URL` | *(Anthropic)* | Only for a compatible gateway. Given with or without a trailing `/v1`. A gateway sees every question and source passage. |
| `ANTHROPIC_EFFORT` | `medium` | `low` to `max`. Thinking is always on with current models, and effort sets its depth. |
| `ANTHROPIC_THINKING_HEADROOM_TOKENS` | `4096` | Added to each request's `max_tokens`, because thinking tokens count towards it. |
| `ANTHROPIC_REFUSAL_FALLBACK` | `true` | Server-side fallbacks (beta). On a safety decline, the API re-runs the request on a fallback model. Set to `false` if a gateway rejects the `anthropic-beta` header. |

## Retrieval

| Variable                  | Default | Description                                                          |
| ------------------------- | ------- | -------------------------------------------------------------------- |
| `RETRIEVAL_TOP_K`         | `8`     | Passages returned by search and given to the model (requests may set 1–50). |
| `RETRIEVAL_CANDIDATES`    | `40`    | Candidates fetched from each retriever before fusion.                |
| `RETRIEVAL_MIN_SCORE`     | `0.2`   | Minimum cosine similarity for a vector hit (`0` disables it).        |
| `RETRIEVAL_HYBRID`        | `true`  | Combine vector and keyword (Postgres full-text) results with reciprocal-rank fusion. |
| `RETRIEVAL_EF_SEARCH`     | `100`   | HNSW `ef_search` (recall vs speed).                                  |
| `RAG_CONTEXT_MAX_TOKENS`  | `6000`  | Token budget for the sources sent to the model.                      |
| `RETRIEVAL_PROFILE_TOP_K` | `4`     | Personal questions (ADR 0042): passages searched in the asker's own profile documents. |
| `RETRIEVAL_REFERENCE_TOP_K` | `6`   | Personal questions: passages from the supporting (reference) documents. |
| `RAG_PROFILE_CONTEXT_SHARE` | `0.35` | Share of the context budget reserved for the profile section (unused share flows on). |
| `RAG_REFERENCE_CONTEXT_SHARE` | `0.45` | Share reserved for reference material; other documents get the rest. |
| `RAG_TRACE_DEBUG`         | `false` | Adds short source excerpts and query signals to the `documind.rag.trace` log. Synthetic data only; refused in production. |

## Voice (ADR 0011, ADR 0018)

| Variable                          | Default                  | Description                                            |
| --------------------------------- | ------------------------ | ------------------------------------------------------ |
| `SPEECH_PROVIDER`                 | `none`                   | `openai` enables DocuMind voice (transcription + speech; uses `OPENAI_API_KEY`). `none`: browser speech only. |
| `STT_MODEL`                       | `gpt-4o-mini-transcribe` | Speech-to-text model.                                  |
| `TTS_MODEL`                       | `gpt-4o-mini-tts`        | Text-to-speech model.                                  |
| `TTS_VOICE`                       | `alloy`                  | Default voice (users can choose another).              |
| `SPEECH_TIMEOUT_SECONDS`          | `60`                     | Provider timeout.                                      |
| `SPEECH_MAX_AUDIO_BYTES`          | `10485760`               | Largest recording accepted for transcription.          |
| `SPEECH_MAX_TEXT_CHARS`           | `4096`                   | Longest text per speech request.                       |
| `RATE_LIMIT_VOICE_PER_USER`       | `120`                    | Transcription and speech requests per user per window. |
| `RATE_LIMIT_VOICE_WINDOW_SECONDS` | `60`                     | Window for the above.                                  |

Each workspace also has a voice policy (`enabled` / `browser` / `disabled`), set by admins in
Settings → Voice. Audio is never stored.

## Figure descriptions

| Variable                       | Default | Description                                                      |
| ------------------------------ | ------- | ---------------------------------------------------------------- |
| `FIGURE_DESCRIPTIONS_ENABLED`  | `false` | Describe images in PDFs with a vision model during processing (one call per figure). |
| `VISION_MODEL`                 | *(LLM_MODEL)* | Model for descriptions.                                    |
| `FIGURE_MAX_PER_DOCUMENT`      | `20`    | Cap per document; extra figures are noted, not described.        |
| `FIGURE_MIN_SIZE_POINTS`       | `72`    | Smaller images (icons, bullets) are ignored.                     |

## Plans, usage and quotas (ADR 0020)

Plans live in code (`domain/billing/plans.py`) and are seeded by migration 0009. Every workspace starts
on **Free**; operators assign plans with `documind-manage plan assign <workspace_id> <plan>
[--override name=json ...]` (audited) and list them with `documind-manage plan list`.

| Variable                        | Default | Description                                                  |
| ------------------------------- | ------- | ------------------------------------------------------------ |
| `TENANT_SETTINGS_CACHE_SECONDS` | `10`    | How long API and worker processes cache a workspace's plan, AI-provider settings and infrastructure pin. Changes made elsewhere apply within this time. |

Quota checks return `402 quota_exceeded` with `{"quota": {"metric", "limit", "used", "resets_at"}}`.
Only platform-billed AI usage counts toward monthly limits.

## Pricing and self-serve billing (ADR 0032)

| Plan | Price per member | Your own storage | Dedicated / your own database | Your own workers |
| --- | --- | --- | --- | --- |
| Free | $0 | – | – | – |
| Pro | $19 a month, or $190 a year | ✓ | – | – |
| Business | $99 a month, or $990 a year | ✓ | ✓ | – |
| Enterprise | By quote (contact sales) | ✓ | ✓ | ✓ |

Prices live in `domain/billing/plans.py` next to the limits, and are shown by the public
`GET /api/v1/plans` and the `/pricing` page. What a workspace may do is always decided by its row in
`workspace_plans`; Stripe only changes that row (audited, `assigned_by = stripe`).

| Variable | Default | Description |
| --- | --- | --- |
| `STRIPE_SECRET_KEY` | *(unset)* | Secret (`sk_…`) or restricted (`rk_…`) key. Unset: no online payments; plans are assigned by operators. |
| `STRIPE_WEBHOOK_SECRET` | *(unset)* | The endpoint's signing secret (`whsec_…`). Webhook URL: `https://HOST/api/v1/billing/webhook`. |
| `STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_ANNUAL` | *(unset)* | Recurring per-unit prices for Pro ($19 a month, $190 a year). |
| `STRIPE_PRICE_BUSINESS_MONTHLY`, `STRIPE_PRICE_BUSINESS_ANNUAL` | *(unset)* | Recurring per-unit prices for Business ($99 a month, $990 a year). |
| `STRIPE_TIMEOUT_SECONDS` | `20` | Per-request timeout for Stripe calls. |
| `BILLING_TRIAL_DAYS` | `14` | Free Pro trial for a workspace's first subscription, without a card; once per workspace and per person. `0` turns trials off. |
| `SALES_EMAIL` | *(unset)* | Where "Contact sales" points (Enterprise, contract plans). |
| `BILLING_SEAT_SYNC_INTERVAL_SECONDS` | `3600` | How often the worker sets each subscription's quantity to the member count. |

All six Stripe values are set together or not at all; a partial setup is rejected at start-up. Setup
steps: [`runbooks/billing.md`](runbooks/billing.md).

## Structured extraction and deadlines (ADR 0034)

Extraction uses the workspace's chat model (its own key or the platform's) and counts towards
`chat_tokens` like answers. Runs execute on the worker (`documind.run_extraction`).

| Variable | Default | Description |
| --- | --- | --- |
| `EXTRACTION_MAX_DOCUMENTS` | `20` | Documents per extraction. |
| `EXTRACTION_WINDOW_TOKENS` | `6000` | Document text per model call; longer documents take several calls. |
| `EXTRACTION_MAX_CALLS_PER_DOCUMENT` | `8` | Cap per document; beyond it only the first part is read (the run says so). |
| `EXTRACTION_MAX_OUTPUT_TOKENS` | `2000` | Per model call. |
| `EXTRACTION_ACTIVE_RUNS_PER_WORKSPACE` | `3` | Queued or running at once. |
| `EXTRACTION_STALE_SECONDS` | `900` | A run without progress for this long is marked failed (`interrupted`). |
| `DEADLINE_REMINDER_INTERVAL_SECONDS` | `3600` | How often the worker sends due reminder emails. |

## Connectors: Google Drive (ADR 0035), and "Continue with Google" (ADR 0040)

One Google OAuth client (type "Web application") serves both. In Google Cloud Console:

1. **APIs & Services → OAuth consent screen:** app name, support email, and your domain. The
   sign-in scopes (`openid`, `email`, `profile`) need no Google review. The Drive scope does
   (see below).
2. **Credentials → Create credentials → OAuth client ID → Web application.** Add both
   redirect URIs:
   - `{PUBLIC_APP_URL}/api/v1/auth/google/callback` (sign-in);
   - `{PUBLIC_APP_URL}/api/v1/connectors/google-drive/callback` (Drive).
3. Put the client ID and secret in `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`,
   set `GOOGLE_SIGNIN_ENABLED=true`, and restart.

| Variable | Default | Description |
| --- | --- | --- |
| `GOOGLE_OAUTH_CLIENT_ID` | *(unset)* | OAuth client of type "Web application". Unset: the connector isn't offered. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | *(unset)* | Its secret. |
| `GOOGLE_SIGNIN_ENABLED` | `false` | "Continue with Google" on the sign-in and sign-up pages for everyone (ADR 0040), using the same client. Needs the client above. |
| `CONNECTOR_SYNC_INTERVAL_SECONDS` | `900` | How often each connection syncs. |
| `CONNECTOR_MAX_FILES_PER_SYNC` | `500` | Downloads per sync; the next sync continues. |
| `CONNECTOR_TIMEOUT_SECONDS` | `60` | Per request to Google. |

Set up in Google Cloud:
1. Create a project and enable the **Google Drive API**.
2. Configure the OAuth consent screen with the scope `https://www.googleapis.com/auth/drive.readonly`.
   It is a restricted scope: apps for the public need Google's verification. Internal apps in one
   Google Workspace don't.
3. Create an OAuth client ID (Web application) with the redirect URI
   `{PUBLIC_APP_URL}/api/v1/connectors/google-drive/callback`.

## Single sign-on and SCIM (ADR 0036)

No environment variables are needed. Organizations on Business or Enterprise set SSO up in
**Settings → Single sign-on**. The page shows the values for the identity provider:

- **Redirect URI:** `{PUBLIC_APP_URL}/api/v1/auth/sso/callback`. Register this exact URL. Scopes:
  `openid email profile`.
- **SCIM base URL:** `{PUBLIC_APP_URL}/api/v1/scim/v2`, with the token from "New SCIM token" as
  the bearer token.

| Variable | Default | Description |
| --- | --- | --- |
| `SSO_SESSION_HOURS` | `12` | Sessions started with SSO end after this, however active the person is. |

**Google Workspace** (the default choice in the settings):
1. In the Google Cloud console, set the OAuth consent screen to **Internal**.
2. Create an **OAuth client ID** of type **Web application** with the redirect URI above.
3. Enter its client ID and secret with the Workspace domains.

Only accounts managed by that Google Workspace can sign in: Google's `hd` claim must match a
domain. Google doesn't support SCIM for custom apps, so admins remove leavers under Members.
Leavers' sessions end within `SSO_SESSION_HOURS` either way.

A new or changed connection waits for an operator to verify domain ownership. See
`runbooks/incident-response.md`, "Verifying an SSO domain". Issuers on private networks are
refused unless they are listed in `INFRASTRUCTURE_ALLOWED_PRIVATE_HOSTS`.

## API keys, MCP server and Slack (ADR 0037)

| Variable | Default | Description |
| --- | --- | --- |
| `RATE_LIMIT_API_KEY_PER_MINUTE` | `120` | Requests per minute per API key (AI calls also count against the creator's AI budget). |
| `SLACK_CLIENT_ID` | *(unset)* | Slack app client ID. If any of the three Slack values is unset, Slack isn't offered. |
| `SLACK_CLIENT_SECRET` | *(unset)* | Slack app client secret. |
| `SLACK_SIGNING_SECRET` | *(unset)* | Verifies every request from Slack. |
| `SLACK_TIMEOUT_SECONDS` | `15` | Per request to Slack. |

API keys and the MCP server need no configuration. Workspaces on Pro and above find them under
**Integrations**. MCP clients use `{PUBLIC_APP_URL}/api/v1/workspaces/{id}/mcp` with the header
`Authorization: Bearer dmk_…`.

Create the Slack app at api.slack.com:
1. **OAuth & Permissions:**
   - Add the redirect URL `{PUBLIC_APP_URL}/api/v1/integrations/slack/callback`.
   - Add the bot scopes `commands`, `app_mentions:read` and `chat:write`.
2. **Slash Commands:** create `/documind` with the request URL
   `{PUBLIC_APP_URL}/api/v1/integrations/slack/commands`.
3. **Event Subscriptions:** set the request URL to
   `{PUBLIC_APP_URL}/api/v1/integrations/slack/events` and subscribe to the bot event
   `app_mention`. Slack verifies the URL when you save it, so the server must already have
   the signing secret.
4. **Distribution:** to let other Slack workspaces install the app, enable public
   distribution.

## Credential vault and your own AI keys (ADR 0019, ADR 0022)

| Variable                     | Default | Description                                                      |
| ---------------------------- | ------- | ---------------------------------------------------------------- |
| `CREDENTIAL_ENCRYPTION_KEYS` | *(unset)* | Key ring `id:base64url(32 bytes)`, comma-separated, newest first. **Required in production.** Without it, AI keys and infrastructure credentials can't be saved (`503 credential_vault_not_configured`). |

Generate a key: `python -c "import os,base64;print('k1:'+base64.urlsafe_b64encode(os.urandom(32)).decode())"`.

Rotation: put the new key first (`k2:...,k1:...`), deploy, run `documind-manage credentials rewrap`, then
remove `k1`. Rewrapping re-encrypts only the per-credential data keys.

Workspace keys are managed in the app (**AI providers**, owners and admins, 2FA step-up). OpenAI is the
only available provider; others are listed as planned.

## Infrastructure independence (ADR 0021)

| Variable                                | Default        | Description                                       |
| --------------------------------------- | -------------- | ------------------------------------------------- |
| `INFRASTRUCTURE_ALLOWED_PRIVATE_HOSTS`  | *(empty)*      | Hosts that may resolve to private, loopback or link-local addresses (on-premises databases and storage). Everything else must be public. Compose dev default: `postgres,minio`. |
| `DEDICATED_DATABASE_ADMIN_URL`          | *(unset)*      | A role on a DocuMind-managed PostgreSQL server that may `CREATE DATABASE` and `CREATE ROLE`, and install pgvector. Unset: dedicated databases aren't offered. |
| `DEDICATED_DATABASE_HOST` / `_PORT`     | *(admin host)* / `5432` | Address the API and workers use for provisioned databases. |
| `DEDICATED_DATABASE_SSLMODE`            | `verify-full`  | TLS mode for provisioned databases (`disable` in the dev Compose stack). |
| `DATAPLANE_POOL_SIZE`                   | `5`            | Connections per dedicated or external database, per process. |
| `DATAPLANE_MAX_OPEN`                    | `20`           | Data-plane engines kept open per process (LRU beyond this). |

Data-plane migrations (dedicated and external databases, `documind` schema):
`alembic -n dataplane -x database_url=postgresql+asyncpg://... upgrade head`. DocuMind runs them itself for
dedicated databases, and for external ones only when the customer ticks "DocuMind may manage the schema".

External databases need PostgreSQL 14+, the `vector` extension installed, and a non-superuser role. In
production `sslmode` must be `verify-full` (system CA bundle).

**Storage providers.** `aws_s3`, `s3_compatible` and `minio` use the S3 adapter. `azure_blob` is
the Azure Blob adapter (MI-6, ADR 0025). An Azure profile maps the fields as follows:

| Field | Azure meaning |
| --- | --- |
| bucket | Container |
| access key ID | Storage account name |
| secret | Account key |
| endpoint | `https://ACCOUNT.blob.core.windows.net` by default |

Path-style endpoints such as Azurite and Azure Stack may carry exactly `/ACCOUNT` as their path.

**Infrastructure migrations** (ADR 0025) have no settings of their own:

- the executor waits `TENANT_SETTINGS_CACHE_SECONDS + 1` for other processes to stop routing to
  the old location;
- it waits up to 15 minutes for running jobs to finish;
- it runs as the Celery task `documind.run_infrastructure_migration`, or through
  `documind-manage migrations run`.

## Conversations

| Variable                           | Default | Description                                                     |
| ---------------------------------- | ------- | --------------------------------------------------------------- |
| `CONVERSATION_HISTORY_TURNS`       | `6`     | Earlier completed exchanges sent to the model (`0` disables memory). |
| `CONVERSATION_HISTORY_MAX_TOKENS`  | `2000`  | Token budget for those turns (most recent kept first).         |
| `CONVERSATION_CONDENSE_FOLLOWUPS`  | `true`  | Rewrite follow-up questions into standalone search queries with the LLM (falls back to "previous question + this one"). |
| `CHAT_STREAM_HEARTBEAT_SECONDS`    | `15`    | SSE keep-alive comment interval while the model is silent.     |
| `CHAT_STREAM_IDLE_SECONDS`         | `90`    | No model progress for this long fails the answer (`llm_idle_timeout`) so "writing…" cannot hang forever on keep-alives alone. |
| `CHAT_STREAM_STALE_SECONDS`        | `300`   | An answer still streaming without a heartbeat for this long is marked failed. |
| `CHAT_CANCEL_POLL_SECONDS`         | `0.5`   | How often a stream checks for a cancel request.                 |

## Rate limits

Fixed windows in Redis. Exceeding one returns 429 with `Retry-After`. If
Redis is unavailable, requests are allowed and an error is logged.

| Variable                              | Default | Applies to                                              |
| ------------------------------------- | ------- | ------------------------------------------------------- |
| `RATE_LIMIT_ENABLED`                  | `true`  | Master switch.                                          |
| `RATE_LIMIT_LOGIN_PER_IP`             | `20`    | Login attempts per client IP per window.                |
| `RATE_LIMIT_LOGIN_PER_EMAIL`          | `10`    | Login attempts per email per window; also password changes per user. |
| `RATE_LIMIT_LOGIN_WINDOW_SECONDS`     | `300`   | Login window.                                           |
| `RATE_LIMIT_AUTH_PER_IP`              | `10`    | Register, verify, resend, forgot and reset, per IP (and per email where given). |
| `RATE_LIMIT_AUTH_WINDOW_SECONDS`      | `600`   | Window for the above.                                   |
| `RATE_LIMIT_REFRESH_PER_IP`           | `60`    | Token refreshes per IP per window.                      |
| `RATE_LIMIT_REFRESH_WINDOW_SECONDS`   | `60`    | Refresh window.                                         |
| `RATE_LIMIT_AI_PER_USER`              | `30`    | Search, ask, send and regenerate requests per user per window. |
| `RATE_LIMIT_AI_WINDOW_SECONDS`        | `60`    | Window for the above.                                   |
| `RATE_LIMIT_OUTBOUND_CHECKS_PER_WORKSPACE` | `20` | Infrastructure and AI-key validations (outbound connections) per workspace per window. |
| `RATE_LIMIT_OUTBOUND_CHECKS_WINDOW_SECONDS` | `3600` | Window for the above.                                |

Customer-worker endpoints (`/worker/v1/*`) are limited to 120 requests per minute per client
address. This limit is fixed.

## Ask DocuMind on the public website (ADR 0044)

Visitors can ask about DocuMind on the landing page before signing up
(`GET`/`POST /api/v1/ask-documind`, no account). Answers come only from DocuMind's product
guide and plan catalog, through DocuMind's own configured AI provider and embedding model
(`LLM_*`, `EMBEDDING_*`); no workspace's key, document, memory or web search is used.
Questions are not stored. DocuMind pays for every answer, so it is bounded:

| Variable                              | Default | Description                                             |
| ------------------------------------- | ------- | ------------------------------------------------------- |
| `PUBLIC_PRODUCT_QA_ENABLED`           | `true`  | Switch. Also off whenever `RATE_LIMIT_ENABLED` is `false`, since nothing would then bound the cost. |
| `PUBLIC_PRODUCT_QA_PER_IP`            | `8`     | Questions per client IP per window.                     |
| `PUBLIC_PRODUCT_QA_WINDOW_SECONDS`    | `600`   | Window for the above.                                   |
| `PUBLIC_PRODUCT_QA_PER_IP_DAILY`      | `40`    | Questions per client IP per day.                        |
| `PUBLIC_PRODUCT_QA_DAILY_LIMIT`       | `500`   | Questions from all visitors together per day.           |

These limits fail closed: if Redis is unavailable, visitors get 429 instead of an answer.
The client IP is the address the API sees (`request.client.host`, after uvicorn's
`--proxy-headers`), the same one the login limits use. The production stack trusts forwarded
headers from any address (`--forwarded-allow-ips '*'`), so a client that sends its own
`X-Forwarded-For` may be able to choose the IP it is counted under; the global daily limit
still applies. Not verified in a deployed environment.
Answers are limited to 1,200 output tokens.

## Email (SMTP)

| Variable                | Default                                  | Description                                     |
| ----------------------- | ---------------------------------------- | ----------------------------------------------- |
| `SMTP_HOST`             | `localhost`                              | SMTP server (`mailpit` inside Compose).          |
| `SMTP_PORT`             | `1025`                                   |                                                 |
| `SMTP_USERNAME`         | *(none)*                                 | Login is used only when username and password are both set. |
| `SMTP_PASSWORD`         | *(none)*                                 |                                                 |
| `SMTP_STARTTLS`         | `false`                                  | Upgrade with STARTTLS. Production requires this or SSL. |
| `SMTP_USE_SSL`          | `false`                                  | Implicit TLS (usually port 465). Mutually exclusive with STARTTLS. |
| `SMTP_TIMEOUT_SECONDS`  | `10`                                     |                                                 |
| `EMAIL_FROM`            | `DocuMind AI <no-reply@documind.local>`  | From header.                                    |

## Production safeguards

With `ENVIRONMENT=production` the backend refuses to start if:

- `DATABASE_URL`, `REDIS_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` or
  `JWT_SECRET_KEY` (or the decoded `MFA_ENCRYPTION_KEY`) contains a development placeholder marker (`change-me`,
  `dev-only`, `insecure`);
- `CORS_ALLOWED_ORIGINS` contains `*`;
- `AUTH_COOKIE_SECURE` is false;
- `PUBLIC_APP_URL` is not `https://`;
- SMTP uses neither STARTTLS nor SSL;
- `EMBEDDING_PROVIDER` or `LLM_PROVIDER` is not `openai`.

## Docker Compose (development) variables

Read by `docker-compose.yml` from the repository-root `.env`:

| Variable                   | Default | Description                                             |
| -------------------------- | ------- | ------------------------------------------------------- |
| `POSTGRES_USER`            | n/a     | Database superuser and application user (development). |
| `POSTGRES_PASSWORD`        | n/a     | Its password.                                           |
| `POSTGRES_DB`              | n/a     | Application database; `<db>_test` is created alongside. |
| `REDIS_PASSWORD`           | n/a     | Redis `requirepass`.                                    |
| `MINIO_ROOT_USER`          | n/a     | MinIO root user (also the backend's S3 key in development). |
| `MINIO_ROOT_PASSWORD`      | n/a     | MinIO root password.                                    |
| `S3_BUCKET`                | n/a     | Bucket name passed to the backend container.            |
| `MINIO_IMAGE`              | `bitnamilegacy/minio:2025.7.23` | See ADR 0006.                   |
| `POSTGRES_HOST_PORT`       | `5432`  | Host port (bound to 127.0.0.1).                         |
| `REDIS_HOST_PORT`          | `6379`  |                                                         |
| `MINIO_API_HOST_PORT`      | `9000`  |                                                         |
| `MINIO_CONSOLE_HOST_PORT`  | `9001`  |                                                         |
| `BACKEND_HOST_PORT`        | `8000`  |                                                         |
| `FRONTEND_HOST_PORT`       | `5173`  |                                                         |
| `MAILPIT_SMTP_HOST_PORT`   | `1025`  | Mailpit SMTP (development mail catcher).                |
| `MAILPIT_UI_HOST_PORT`     | `8025`  | Mailpit web UI: read every email the app sends.         |

Inside Compose, the backend container receives `DATABASE_URL`, `REDIS_URL` and
the `S3_*` values built from the infrastructure variables above, using service
hostnames (`postgres`, `redis`, `minio`). The `localhost` URLs in `.env` apply
only to native runs. Compose defaults `EMBEDDING_PROVIDER` and `LLM_PROVIDER`
to `local`, so the stack runs without an API key.

## Frontend

| Variable                 | Default                 | Description                                   |
| ------------------------ | ----------------------- | --------------------------------------------- |
| `VITE_API_PROXY_TARGET`  | `http://localhost:8000` | Where the Vite dev server proxies `/api`.     |


## End-to-end tests (Playwright)

| Variable          | Default                  | Description                                   |
| ----------------- | ------------------------ | --------------------------------------------- |
| `E2E_BASE_URL`    | `http://localhost:5173`  | App under test.                               |
| `E2E_MAILPIT_URL` | `http://localhost:8025`  | Mailpit API used to read verification and invitation emails. |
| `E2E_SCREENSHOTS` | *(unset)*                | Directory for journey screenshots.            |

Run with `make e2e` against a running stack. Each run creates accounts, so the auth rate limits apply.

## Monitoring

| Variable        | Default   | Description |
| --------------- | --------- | ----------- |
| `METRICS_TOKEN` | *(unset)* | Bearer token for `GET /api/v1/metrics` (Prometheus format). Unset: the endpoint answers 404. The production proxy never forwards it, so scrape it on the internal network. |
| `TLS_CERTIFICATE_FILE` | *(unset)* | PEM certificate nginx serves, mounted read-only (production compose: `/etc/documind/tls/live/${SERVER_NAME}/fullchain.pem`). `/api/v1/metrics` then reports its expiry, and the TLS alerts fire before a failed renewal takes the site down. |

## Production stack (`deploy/production/.env`)

Read by `deploy/production/docker-compose.yml` in addition to the application settings above.
[`runbooks/deployment.md`](runbooks/deployment.md) describes the procedure.

| Variable | Description |
| --- | --- |
| `SERVER_NAME` | Public hostname. Sets `PUBLIC_APP_URL`, CORS and the TLS certificate |
| `LETSENCRYPT_EMAIL`, `LETSENCRYPT_STAGING` | Let's Encrypt account; `true` uses the staging CA for a dry run |
| `DOCUMIND_IMAGE`, `DOCUMIND_WEB_IMAGE`, `DOCUMIND_BACKUP_IMAGE` | Image tags to run. Pin release tags |
| `DOCUMIND_ENV_FILE` | Alternative env file (default `.env`) |
| `API_WORKERS` | Uvicorn worker processes (default 3: about one per vCPU) |
| `WORKER_CONCURRENCY` | Celery processes per worker container (default 2) |
| `REDIS_PASSWORD` | Required; generated |
| `POSTGRES_PASSWORD` | Only with the `bundled-db` profile |
| `PGURL` | libpq URL of the control-plane database, for backups |
| `DATAPLANE_PGURLS` | Space-separated libpq URLs of dedicated databases, for backups |
| `BACKUP_AT`, `RETENTION_DAYS` | Daily backup time (UTC) and local retention |
| `BACKUP_OFFSITE_BUCKET`, `BACKUP_S3_ENDPOINT_URL`, `BACKUP_S3_REGION`, `BACKUP_S3_ACCESS_KEY_ID`, `BACKUP_S3_SECRET_ACCESS_KEY` | Offsite copy, with separate write-only credentials |

## Customer-hosted worker (`deploy/customer-worker/.env`)

| Variable | Description |
| --- | --- |
| `DOCUMIND_URL`, `DOCUMIND_WORKER_TOKEN` | Control plane address and the token issued at registration |
| `WORKER_NAME`, `WORKER_POLL_SECONDS` | Label and poll interval |
| `DATAPLANE_URL` | The customer's database (the same one registered in Infrastructure) |
| `S3_*`, or `STORAGE_PROVIDER=azure_blob` with `AZURE_STORAGE_ACCOUNT`, `AZURE_STORAGE_KEY`, `AZURE_CONTAINER`, `AZURE_BLOB_ENDPOINT` | The customer's storage |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `OPENAI_API_KEY`, `OPENAI_BASE_URL` | Must match the workspace's model. The worker refuses to run otherwise |

## Tests

| Variable | Description |
| --- | --- |
| `AZURITE_BLOB_URL` | Azurite blob endpoint for `test_azure_storage.py` (default `http://127.0.0.1:10000/devstoreaccount1`). Start it with `docker compose --profile azure up -d azurite`; the tests skip when it isn't running |

## Runtime image (uvicorn)

| Variable              | Description                                                                          |
| --------------------- | ------------------------------------------------------------------------------------ |
| `FORWARDED_ALLOW_IPS` | IPs trusted to set `X-Forwarded-*` headers (set to the reverse proxy in Phase 10).   |
