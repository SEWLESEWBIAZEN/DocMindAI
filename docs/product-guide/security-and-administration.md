# Security and administration

How DocuMind separates workspaces, controls access, and what admins and owners can manage.

## Workspaces keep data apart

Status: Available

Everything in DocuMind belongs to exactly one workspace. Every request is checked on DocuMind's
server against the workspace and the person's role; screens only hide what a role can't do. An
automated test calls every workspace feature as a member of another workspace and expects to be
refused, and new features are covered automatically.

DocuMind has not yet had an independent penetration test.

## Roles

Status: Available

| Role | Can |
|---|---|
| **Owner** | Everything, including billing, where data is stored, and deleting the organization |
| **Admin** | Manage members, roles and settings; restrict collections; manage connectors, integrations, API keys, AI keys and single sign-on; approve workspace knowledge; see usage and the audit log; archive or delete any document |
| **Member** | Upload and organize documents, ask questions, extract information, send agreements, archive their own uploads |
| **Viewer** | Read documents and ask questions |

Custom roles are not supported.

## Members and invitations

Status: Available

Admins invite people by email, change their roles and remove them from **Members**. People can
leave a workspace themselves.

## Two-step verification

Status: Available

- Second steps: an **authenticator app**, **email codes**, or a **passkey**; plus one-time
  **recovery codes**.
- Sensitive actions ask you to confirm your second step again: deleting documents, creating API
  keys, setting up single sign-on, adding AI keys, connecting Google Drive or Slack, changing
  where data is stored, signing an agreement inside the app.
- Admins can **require two-step verification** for everyone in an organization.
- If you lose every second step, you can ask support to reset it; the request is reviewed and
  then takes effect after a delay.

### Passkeys

Status: Available (as a second step); Planned (passwordless sign-in)

A passkey can confirm your sign-in after your password. Signing in with a passkey instead of a
password is planned.

## Single sign-on

Status: Not fully verified; configuration-dependent

Organizations can let members sign in through their company's identity provider using
**OpenID Connect** (for example Google Workspace, Okta or Microsoft Entra ID). Before it works,
DocuMind's operator must confirm that the organization owns its email domains, so nobody can
claim someone else's domain. DocuMind checks the provider's signature, the intended audience,
expiry and that the email address is verified and belongs to the organization's domains. It has
been tested with a simulated identity provider only.

**SAML is not supported.**

## SCIM provisioning

Status: Not fully verified

With single sign-on active, an organization's identity provider can create, update and
deactivate members through SCIM 2.0. Only people in the organization's email domains are
accepted, and removing someone takes them out of that organization only. **Groups are not
supported**, only users. Google Workspace doesn't offer SCIM for apps like DocuMind; use a
provider such as Okta or Microsoft Entra ID. Tested against the SCIM protocol only, not with a
real provider.

## Audit log

Status: Available

Admins can read the workspace's audit log of administrative and security events.

## Privacy between colleagues

Status: Available

- Conversations are private to the person who started them.
- Personal memories are visible only to their owner; admins can't read them.
- Answer ratings: admins see counts, and see a question and answer only if the member chose to
  share it.

## AI keys and billing

Status: Available (OpenAI keys)

Admins can add the workspace's own OpenAI key; it is encrypted and never shown again. **Use my
key only** prevents DocuMind's key from ever being used. Owners manage the subscription. See
[integrations](integrations.md).

## Where data is stored

Status: Configuration-dependent (owners choose, the plan decides which options exist, and each option's status is in [integrations](integrations.md))

Owners choose the storage and database for an organization's documents and conversations, and
approve moving existing data. Credentials for your own storage or database are stored
encrypted. Connections to your own infrastructure go only to addresses that are allowed, which
prevents DocuMind from being pointed at internal systems by mistake.

## Your account

Status: Available

From your profile you can change your email address (confirmed from the new address), change
your password, sign out on every device, download all your data, and delete your account.
Owners can delete an organization after confirming their second step.

## Usage and limits

Status: Available

Admins see the plan, its limits and the workspace's AI usage for the month on **Usage**. Plans
and their limits come from DocuMind's plan catalog.

## Security practices

- Sign-in sessions use short-lived access tokens with refresh cookies that are replaced on use.
- Secrets such as AI keys, storage and database credentials, SCIM tokens and API keys are
  encrypted or stored only as hashes, and kept out of logs.
- Sign-in and AI requests are rate-limited.
- Not yet done: an independent penetration test, and manual screen-reader accessibility
  testing (automated accessibility checks are run).
