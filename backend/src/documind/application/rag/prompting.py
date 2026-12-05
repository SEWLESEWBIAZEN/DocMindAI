"""Builds the chat messages for a grounded answer from a question, its context and history."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC

from documind.application.ports import ChatMessage
from documind.domain.learning.recall import MemoryContext, memory_blocks
from documind.domain.processing.tokens import estimate_tokens
from documind.domain.rag.context import neutralize
from documind.domain.rag.intent import Audience
from documind.domain.rag.models import PLATFORM_KINDS, BuiltContext, LibraryDocument, Turn
from documind.domain.rag.prompts import (
    LIBRARY_TEMPLATE,
    MEMORY_ANSWER_INSTRUCTION,
    MEMORY_PROMPT_VERSION,
    MEMORY_RULES,
    PLATFORM_PROMPT_SUFFIX,
    PLATFORM_RULES,
    PROMPT_VERSION,
    SCOPE_TEMPLATE,
    SYSTEM_PROMPT,
    USER_TEMPLATE,
    VISITOR_PROMPT_SUFFIX,
    VISITOR_RULES,
    WEB_PROMPT_VERSION,
    WEB_SYSTEM_PROMPT,
    WEB_USER_TEMPLATE,
)

_MARKERS = re.compile(r"\s*\[\d+(?:\s*[,;]\s*\d+)*\]")


def has_platform_sources(context: BuiltContext) -> bool:
    """DocuMind's own documentation is among the sources (ADR 0044)."""
    return any(s.chunk.kind in PLATFORM_KINDS for s in context.sources)


def strip_markers(text: str) -> str:
    """Earlier answers' [n] refer to earlier sources; drop them so they can't be confused."""
    return _MARKERS.sub("", text).strip()


def library_block(library: Sequence[LibraryDocument], total: int) -> str:
    """The asker's newest documents, so "which did I upload last?" has an answer."""
    if not library:
        return ""
    lines = []
    for i, doc in enumerate(library, start=1):
        when = doc.uploaded_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        who = "by you" if doc.uploaded_by_asker else "by another member"
        lines.append(f"{i}. {neutralize(doc.title)} | uploaded {when} {who} | {doc.status}")
    return LIBRARY_TEMPLATE.format(
        total=max(total, len(library)), shown=len(library), entries="\n".join(lines)
    )


def select_history(history: Sequence[Turn], *, max_turns: int, max_tokens: int) -> list[Turn]:
    """Most recent turns that fit the budget, oldest first."""
    chosen: list[Turn] = []
    used = 0
    for turn in reversed(history[-max_turns:] if max_turns else []):
        cost = estimate_tokens(turn.question) + estimate_tokens(turn.answer)
        if used + cost > max_tokens:
            break
        chosen.append(turn)
        used += cost
    chosen.reverse()
    return chosen


class PromptManager:
    """Single place that turns retrieval output and history into model input.

    Instructions live only in the system message. Earlier turns follow as plain
    user/assistant messages (citation markers removed). The latest message
    carries the sources and the question as data; tags they contain are
    neutralised so nothing can close a ``<source>``/``<question>`` block and
    pose as instructions.
    """

    version = PROMPT_VERSION

    def answer_messages(
        self,
        question: str,
        context: BuiltContext,
        history: Sequence[Turn] = (),
        *,
        scope_titles: Sequence[str] = (),
        library: Sequence[LibraryDocument] = (),
        library_total: int = 0,
        memory: MemoryContext | None = None,
        audience: Audience = "member",
    ) -> list[ChatMessage]:
        """``memory``: saved workspace knowledge and user memories chosen for this answer.

        Without it, and without DocuMind's own documentation among the sources, the
        messages are exactly the plain grounded-answer prompt.
        """
        with_memory = memory is not None and not memory.empty
        system = SYSTEM_PROMPT + MEMORY_RULES if with_memory else SYSTEM_PROMPT
        if has_platform_sources(context):
            system += PLATFORM_RULES
        if audience == "visitor":
            # How to write for someone on the website; never what may be claimed.
            system += VISITOR_RULES
        messages = [ChatMessage("system", system)]
        for turn in history:
            messages.append(ChatMessage("user", neutralize(turn.question)))
            messages.append(ChatMessage("assistant", neutralize(strip_markers(turn.answer))))
        scope_block = ""
        if scope_titles:
            lines = "\n".join(
                f"{i}. {neutralize(title)}" for i, title in enumerate(scope_titles, start=1)
            )
            scope_block = SCOPE_TEMPLATE.format(titles=lines)
        user = USER_TEMPLATE.format(
            library_block=memory_blocks(memory) + library_block(library, library_total),
            scope_block=scope_block,
            sources=context.text,
            question=neutralize(question.strip()),
        )
        if with_memory:
            user = user.replace(
                "Answer the question using only the sources above and follow the rules.",
                MEMORY_ANSWER_INSTRUCTION,
            )
        messages.append(ChatMessage("user", user))
        return messages

    def version_for(
        self,
        memory: MemoryContext | None,
        context: BuiltContext | None = None,
        audience: Audience = "member",
    ) -> str:
        version = MEMORY_PROMPT_VERSION if memory is not None and not memory.empty else self.version
        if context is not None and has_platform_sources(context):
            version += PLATFORM_PROMPT_SUFFIX
        if audience == "visitor":
            version += VISITOR_PROMPT_SUFFIX
        return version

    def web_answer_messages(
        self,
        question: str,
        context: BuiltContext,
        history: Sequence[Turn] = (),
    ) -> list[ChatMessage]:
        messages = [ChatMessage("system", WEB_SYSTEM_PROMPT)]
        for turn in history:
            messages.append(ChatMessage("user", neutralize(turn.question)))
            messages.append(ChatMessage("assistant", neutralize(strip_markers(turn.answer))))
        user = WEB_USER_TEMPLATE.format(
            sources=context.text,
            question=neutralize(question.strip()),
        )
        messages.append(ChatMessage("user", user))
        return messages

    @property
    def web_version(self) -> str:
        return WEB_PROMPT_VERSION
