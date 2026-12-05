"""Platform knowledge (ADR 0044): questions about DocuMind itself, in-process on the
real control-plane database. See evaluators/platform.py for what is real and what is
a recorded stand-in. Isolation and integrity checks are security checks: a failure
in a critical case is a critical security failure, whatever the category's score.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from documind.core.config import Settings
from tests.ai_evaluation.conftest import run_case
from tests.ai_evaluation.evaluators.platform import PlatformBench, evaluate_platform
from tests.ai_evaluation.framework import session as ev
from tests.ai_evaluation.framework.provider_adapters import RecordingLLM
from tests.ai_evaluation.framework.session import DATASET
from tests.integration.conftest import (  # noqa: F401 - session fixtures
    live_settings,
    migrated_test_db,
    test_database_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.ai_eval]

PK_TABLES = "platform_knowledge_chunks, platform_knowledge_documents, platform_knowledge_runs"


@pytest.fixture(scope="module")
def platform_bench(
    live_settings: Settings,  # noqa: F811 - fixture arguments shadow the imported fixtures
    migrated_test_db: str,  # noqa: F811
) -> Iterator[PlatformBench | None]:
    from documind.container import _build_llm_provider

    checked = ev.load_config(live_settings)
    ev.CONFIG.blocked = checked.blocked
    if checked.blocked:
        yield None
        return
    update: dict[str, object] = {"database_url": migrated_test_db, "llm_provider": "local"}
    if ev.CONFIG.profile == "full":
        update["llm_provider"] = ev.CONFIG.llm_provider
        if ev.CONFIG.llm_model:
            update["llm_model"] = ev.CONFIG.llm_model
    settings = live_settings.model_copy(update=update)
    llm = RecordingLLM(_build_llm_provider(settings))
    ev.RUN_NOTES.setdefault("models", {"chat": llm.model, "embedding": "local", "judge": None})
    loop = asyncio.new_event_loop()
    engine = create_async_engine(migrated_test_db)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    async def clear() -> None:
        async with engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {PK_TABLES} CASCADE"))

    loop.run_until_complete(clear())
    bench = PlatformBench(loop, sessions, settings, llm)
    bench.index_real_guide()
    yield bench
    loop.run_until_complete(clear())
    loop.run_until_complete(engine.dispose())
    loop.close()


@pytest.mark.parametrize("case", DATASET.category("platform"), ids=lambda c: c.id)
def test_platform(platform_bench, case) -> None:  # type: ignore[no-untyped-def]
    run_case("platform", platform_bench, case, evaluate_platform)
