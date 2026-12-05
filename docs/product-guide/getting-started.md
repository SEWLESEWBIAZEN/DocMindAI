# Getting started

## Create an account

Status: Available

1. Open the sign-up page and enter your name, email address and a password.
2. Open the verification email and confirm your address.
3. Sign in. DocuMind creates a **personal workspace** for you.

DocuMind always shows the same response after sign-up, whether or not the address already has
an account, so nobody can use sign-up to find out who uses DocuMind. Sign-up is rate-limited.

The verification email needs working email delivery on DocuMind's side. "Continue with
Google" appears only if the operator has set it up (status: not fully verified).

## Workspaces

Status: Available

- A **personal workspace** belongs to you alone.
- An **organization workspace** is shared with colleagues. Everything in DocuMind (documents,
  conversations, memories, agreements, keys) belongs to exactly one workspace, and nothing
  crosses from one workspace to another.
- You can belong to several organizations and switch between them.

## Join an organization

Status: Available

An admin invites you by email. Accept the invitation from the email or from your profile's
invitations list. The organization then appears in your workspace switcher, with the role the
admin chose.

If the organization requires two-step verification, you set it up before you can use the
workspace. If the organization uses SCIM provisioning, its identity provider adds and removes
people instead of invitations.

## Sign in with your company account

Status: Not fully verified; configuration-dependent

Enter your work email on the sign-in page. If your organization has set up single sign-on,
DocuMind sends you to your company's identity provider and signs you in when you return,
creating your account on first use. This works only with OpenID Connect providers (not SAML),
and only after DocuMind's operator has confirmed that your organization owns its email
domains.

## Turn on two-step verification

Status: Available

From your profile's security settings choose an authenticator app, email codes, or a passkey
as the second step. Save the recovery codes shown once. Sensitive actions (deleting documents,
creating API keys, setting up single sign-on, adding AI keys, signing an agreement inside the
app) ask you to confirm your second step again.

## Your first document

Status: Available

1. Open **Upload** and choose PDF, Word (DOCX), plain text or Markdown files.
2. Wait for the status to change from *processing* to *ready*.
3. Open **Chat** and ask a question about it. The answer cites the page it came from; click a
   citation to open the passage.

New workspaces can also load DocuMind's sample documents to try things out (they count toward
your quotas and can be removed).

## Who can do what

| Role | Typical abilities |
|---|---|
| Owner | Everything an admin can do, plus billing, data location and deleting the organization |
| Admin | Members and roles, restricted collections, connectors, integrations, AI keys, single sign-on |
| Member | Upload, organize, ask, extract, send agreements (if the plan includes signing) |
| Viewer | Read documents and ask questions; can't upload |

Every permission is checked by DocuMind's server, not only hidden in the screens.

## Next steps

- [Document management](document-management.md)
- [Document intelligence](document-intelligence.md)
- [Document signing](document-signing.md)
