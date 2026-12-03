"""DocuMind Sign emails (design §10). Every interpolated value is HTML-escaped.

Links carry the token in the URL fragment (``/sign#dms_…``): browsers never send the
fragment to a server, so it stays out of access logs and ``Referer`` headers.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

from documind.application.identity.emails import _html
from documind.application.ports import EmailMessage


def sign_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/sign#{token}"


def _quote(message: str | None) -> tuple[str, str]:
    if not message:
        return "", ""
    text = f'\n\nMessage from the sender:\n"{message}"'
    html = (
        '<blockquote style="margin:12px 0;padding:8px 12px;border-left:3px solid #0e7490;'
        f'color:#3f3f46;white-space:pre-wrap">{escape(message)}</blockquote>'
    )
    return text, html


def invitation(
    *,
    to: str,
    recipient_name: str,
    sender_name: str,
    workspace_name: str,
    title: str,
    message: str | None,
    url: str,
    expires_at: datetime | None,
    approver: bool,
) -> EmailMessage:
    action = "review and approve" if approver else "review and sign"
    expiry = f" The link works until {expires_at:%d %B %Y}." if expires_at else ""
    quote_text, quote_html = _quote(message)
    return EmailMessage(
        to=to,
        subject=f"{sender_name} sent you “{title}” to {'approve' if approver else 'sign'}",
        text=(
            f"Hi {recipient_name},\n\n{sender_name} at {workspace_name} sent you “{title}” to "
            f"{action}.{quote_text}\n\nOpen the document:\n{url}\n\n{expiry.strip()}\n"
            "Don't forward this email: the link lets anyone who has it act as you."
        ),
        html=_html(
            f"Please {action}: {title}",
            f"<p>Hi {escape(recipient_name)},</p><p>{escape(sender_name)} at "
            f"{escape(workspace_name)} sent you <strong>{escape(title)}</strong> to "
            f"{action}.</p>{quote_html}<p style='color:#52525b;font-size:13px'>{escape(expiry)} "
            "Don't forward this email: the link lets anyone who has it act as you.</p>",
            "Review document",
            url,
        ),
    )


def completed(*, to: str, name: str, title: str, url: str | None) -> EmailMessage:
    tail = "Download the signed copy and the completion certificate:" if url else ""
    return EmailMessage(
        to=to,
        subject=f"Completed: {title}",
        text=f"Hi {name},\n\nEveryone has signed “{title}”.\n\n{tail}\n{url or ''}".rstrip(),
        html=_html(
            f"Completed: {title}",
            f"<p>Hi {escape(name)},</p><p>Everyone has signed <strong>{escape(title)}</strong>."
            "</p>",
            "Download the signed copy" if url else None,
            url,
        ),
    )


def declined(*, to: str, name: str, title: str, by: str, reason: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Declined: {title}",
        text=f"Hi {name},\n\n{by} declined to sign “{title}”, so it can't be completed.\n\n"
        f'Their reason:\n"{reason}"',
        html=_html(
            f"Declined: {title}",
            f"<p>Hi {escape(name)},</p><p>{escape(by)} declined to sign "
            f"<strong>{escape(title)}</strong>, so it can't be completed.</p>"
            f'<blockquote style="margin:12px 0;padding:8px 12px;border-left:3px solid #a1a1aa;'
            f'white-space:pre-wrap">{escape(reason)}</blockquote>',
        ),
    )


def voided(*, to: str, name: str, title: str, reason: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Cancelled: {title}",
        text=f"Hi {name},\n\n“{title}” was cancelled by the sender and can no longer be signed."
        f'\n\nReason:\n"{reason}"',
        html=_html(
            f"Cancelled: {title}",
            f"<p>Hi {escape(name)},</p><p><strong>{escape(title)}</strong> was cancelled by the "
            "sender and can no longer be signed.</p>"
            f'<blockquote style="margin:12px 0;padding:8px 12px;border-left:3px solid #a1a1aa;'
            f'white-space:pre-wrap">{escape(reason)}</blockquote>',
        ),
    )
