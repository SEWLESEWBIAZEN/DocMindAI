"""Plans and prices as platform knowledge (ADR 0044 decision 4).

Answers about plans and prices come from the live plan catalog — the same data
as the public ``GET /api/v1/plans`` and the pricing page — never from the
product guide, which states no prices. The text below is generated from that
catalog each time, so it can't drift from what customers are charged.
"""

from __future__ import annotations

import uuid
from typing import Any

from documind.application.billing.subscriptions import annual_months_charged, catalog
from documind.core.config import Settings
from documind.domain.billing.plans import GIB, Entitlements, Plan
from documind.domain.rag.models import KnowledgeDomain, RetrievedChunk, SourceKind

PLAN_CATALOG_TITLE = "DocuMind plan catalog"
WORKSPACE_PLAN_TITLE = "Your workspace's plan"
PLAN_CATALOG_REF = "plan-catalog"
WORKSPACE_PLAN_REF = "workspace-plan"

#: The audit's finding (docs/product-knowledge): payments were tested only against a stand-in.
PAYMENT_CAVEAT = (
    "Note: online payment (checkout, plan changes and the billing portal, through Stripe) has "
    "only been tested against a stand-in for Stripe, not against Stripe itself."
)

_NS = uuid.UUID("2f0c5a52-7a43-4c2e-9d1e-0044c0ffee44")


def _money(cents: int) -> str:
    text = f"${cents / 100:,.2f}"
    return text.removesuffix(".00")


def _count(value: int | None, unit: str) -> str:
    return f"unlimited {unit}" if value is None else f"up to {value:,} {unit}"


def _amount(value: int | None, unit: str) -> str:
    return "unlimited" if value is None else f"{value:,} {unit}"


def _limits(ents: Entitlements | dict[str, Any]) -> list[str]:
    e = ents.to_dict() if isinstance(ents, Entitlements) else ents
    storage = e["storage_bytes"]
    audio = e["audio_seconds"]
    minutes = None if audio is None else audio // 60
    lines = [
        f"Members: {_count(e['max_members'], 'members')}.",
        f"Documents: {_count(e['max_documents'], 'documents')}.",
        "Storage: unlimited." if storage is None else f"Storage: {storage // GIB:,} GB.",
        "AI usage on DocuMind's own AI keys, per month: "
        f"chat {_amount(e['chat_tokens'], 'tokens')}, "
        f"embeddings {_amount(e['embedding_tokens'], 'tokens')}, "
        f"audio {_amount(minutes, 'minutes')}.",
        "Bring your own AI key: " + ("included." if e["byok"] else "not included."),
    ]
    if e["signing"]:
        per_month = e["agreements_per_month"]
        recipients = e["recipients_per_agreement"]
        lines.append(
            "Document signing: included ("
            + ("unlimited agreements" if per_month is None else f"{per_month:,} agreements")
            + " a month, "
            + ("unlimited recipients" if recipients is None else f"up to {recipients} recipients")
            + " per agreement)."
        )
    else:
        lines.append("Document signing: not included.")
    extras = [
        label
        for key, label in (
            ("custom_storage", "your own object storage"),
            ("dedicated_database", "a dedicated database"),
            ("external_database", "your own (external) database"),
            ("customer_workers", "processing on your own servers"),
        )
        if e[key]
    ]
    if extras:
        lines.append("Infrastructure options: " + ", ".join(extras) + ".")
    return lines


def render_catalog(settings: Settings) -> str:
    """The plan catalog as plain text, from the same data as the pricing page."""
    out = [f"{PLAN_CATALOG_TITLE} (prices in US dollars, per member):"]
    months = annual_months_charged()
    for entry in catalog(settings):
        out.append("")
        out.append(f"{entry['name']} plan: {entry['description']}")
        monthly = entry["monthly_cents_per_member"]
        if entry["contact_sales"]:
            price = "Price: by quote; contact sales"
            if settings.sales_email:
                price += f" ({settings.sales_email})"
            out.append(price + ".")
        elif monthly == 0:
            out.append("Price: free.")
        else:
            out.append(
                f"Price: {_money(monthly)} per member per month, or "
                f"{_money(entry['annual_cents_per_member'])} per member per year "
                f"(annual billing charges {months} months)."
            )
            if entry["self_serve"]:
                out.append("Can be bought in the app by a workspace owner.")
            else:
                out.append("Online checkout isn't enabled on this installation; contact sales.")
        if entry["trial_days"]:
            out.append(f"Free trial: {entry['trial_days']} days, once per workspace.")
        out.extend(_limits(entry["entitlements"]))
    out.append("")
    out.append(PAYMENT_CAVEAT)
    return "\n".join(out)


def render_workspace_plan(plan: Plan, ents: Entitlements, adjusted: bool) -> str:
    out = [f"This workspace is on the {plan.name} plan."]
    if adjusted:
        out.append("Some of its limits were adjusted for this workspace; the limits below apply.")
    out.extend(_limits(ents))
    return "\n".join(out)


def catalog_chunk(text: str, *, title: str, ref: str) -> RetrievedChunk:
    """A synthetic passage for the answer context. It has no document row: its
    citation carries no document id (ADR 0044)."""
    ident = uuid.uuid5(_NS, ref)
    return RetrievedChunk(
        chunk_id=ident,
        document_id=ident,
        document_title=title,
        chunk_index=0,
        text=text,
        page_start=None,
        page_end=None,
        heading_path=(),
        score=1.0,
        domain=KnowledgeDomain.PLATFORM_KNOWLEDGE,
        source_ref=ref,
        kind=SourceKind.PLAN_CATALOG,
    )
