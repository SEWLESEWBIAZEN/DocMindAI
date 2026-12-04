"""Build retrieval and answering from settings (shared by the API and the worker)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from documind.application.ai.resolver import WorkspaceAI
from documind.application.ports import WebSearchProvider
from documind.application.rag.condense import QueryCondenser
from documind.application.rag.orchestrator import GenerationOptions, RAGOrchestrator
from documind.application.rag.retrieval import RetrievalOptions, RetrievalService
from documind.core.config import Settings
from documind.infrastructure.websearch import DuckDuckGoWebSearch


def retrieval_service(session: AsyncSession, s: Settings, ai: WorkspaceAI) -> RetrievalService:
    return RetrievalService(
        session,
        ai.embeddings,
        RetrievalOptions(
            top_k=s.retrieval_top_k,
            candidates=s.retrieval_candidates,
            min_similarity=s.retrieval_min_score,
            hybrid=s.retrieval_hybrid,
            ef_search=s.retrieval_ef_search,
            profile_k=s.retrieval_profile_top_k,
            reference_k=s.retrieval_reference_top_k,
        ),
    )


def web_search_provider(s: Settings) -> WebSearchProvider | None:
    if s.web_search_provider == "duckduckgo":
        return DuckDuckGoWebSearch(timeout_seconds=s.web_search_timeout_seconds)
    return None


def rag_orchestrator(retrieval: RetrievalService, s: Settings, ai: WorkspaceAI) -> RAGOrchestrator:
    return RAGOrchestrator(
        retrieval,
        ai.llm,
        GenerationOptions(
            max_output_tokens=s.llm_max_output_tokens,
            temperature=s.llm_temperature,
            context_max_tokens=s.rag_context_max_tokens,
            history_max_turns=s.conversation_history_turns,
            history_max_tokens=s.conversation_history_max_tokens,
            web_search_max_results=s.web_search_max_results,
            profile_share=s.rag_profile_context_share,
            reference_share=s.rag_reference_context_share,
            trace_debug=s.rag_trace_debug,
        ),
        condenser=QueryCondenser(
            ai.llm, enabled=s.conversation_condense_followups, temperature=s.llm_temperature
        ),
        web_search=web_search_provider(s),
    )
