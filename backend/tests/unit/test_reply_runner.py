import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from documind.application.conversations.streaming import (
    ReplyCancelled,
    ReplyCompleted,
    ReplyDelta,
    ReplyEvent,
    ReplyFailed,
    ReplyHeartbeat,
    ReplyRunner,
    ReplyStarted,
    StreamOptions,
)
from documind.application.conversations.views import MessageInfo
from documind.application.rag.orchestrator import (
    AnswerCompleted,
    AnswerDelta,
    AnswerEvent,
    AnswerUsage,
    RagAnswer,
)
from documind.domain.errors import ServiceUnavailableError
from documind.infrastructure.cache.cancellation import InMemoryCancellationRegistry

MID = uuid.uuid4()


def info(status: str = "streaming", content: str = "", code: str | None = None) -> MessageInfo:
    return MessageInfo(
        id=MID,
        conversation_id=uuid.uuid4(),
        sequence=2,
        role="assistant",
        content=content,
        status=status,
        reply_to_id=uuid.uuid4(),
        answer_status=None,
        model=None,
        prompt_version=None,
        retrieval_mode=None,
        input_tokens=0,
        output_tokens=0,
        embedding_tokens=0,
        latency_ms=None,
        warnings=(),
        error_code=code,
        superseded=False,
        created_at=datetime.now(UTC),
        completed_at=None,
    )


RESULT = RagAnswer(
    answer="Ninety days [1].",
    status="grounded",
    citations=(),
    sources=(),
    warnings=(),
    model="m",
    prompt_version="v",
    retrieval_mode="hybrid",
    usage=AnswerUsage(1, 2, 3),
)


class FakeFinalizer:
    def __init__(self, complete_returns: bool = True) -> None:
        self.completed: list[RagAnswer] = []
        self.stopped: list[tuple[str, str, str]] = []
        self.partials: list[str] = []
        self.touched = 0
        self._complete_returns = complete_returns

    async def complete(self, message_id: uuid.UUID, result: RagAnswer) -> MessageInfo | None:
        self.completed.append(result)
        return info("completed", result.answer) if self._complete_returns else None

    async def stop(
        self, message_id: uuid.UUID, partial: str, *, status: str, error_code: str
    ) -> MessageInfo | None:
        self.stopped.append((partial, status, error_code))
        return info(status, partial, error_code)

    async def touch(self, message_id: uuid.UUID) -> bool:
        self.touched += 1
        return True

    async def save_partial(self, message_id: uuid.UUID, partial: str) -> bool:
        self.partials.append(partial)
        return True


class ScriptedOrchestrator:
    def __init__(self, script: list[Any], delay: float = 0.0) -> None:
        self.script = script
        self.delay = delay
        self.closed = False

    async def stream_prepared(self, prepared: Any) -> AsyncIterator[AnswerEvent]:
        try:
            for step in self.script:
                if self.delay:
                    await asyncio.sleep(self.delay)
                if isinstance(step, BaseException):
                    raise step
                yield step
        finally:
            self.closed = True


def runner(
    orchestrator: ScriptedOrchestrator,
    finalizer: FakeFinalizer,
    cancellation: InMemoryCancellationRegistry | None = None,
    **options: float,
) -> ReplyRunner:
    return ReplyRunner(
        cast(Any, orchestrator),
        cast(Any, finalizer),
        cancellation or InMemoryCancellationRegistry(),
        StreamOptions(**{"heartbeat_seconds": 5.0, "cancel_poll_seconds": 0.01, **options}),
    )


STARTED = ReplyStarted(None, info())


async def events_of(stream: AsyncIterator[ReplyEvent]) -> list[ReplyEvent]:
    return [e async for e in stream]


async def test_completes_and_persists() -> None:
    fin = FakeFinalizer()
    script = [AnswerDelta("Ninety "), AnswerDelta("days."), AnswerCompleted(RESULT)]
    events = await events_of(
        runner(ScriptedOrchestrator(script), fin).run(cast(Any, None), STARTED)
    )
    assert isinstance(events[0], ReplyStarted)
    assert [e.text for e in events if isinstance(e, ReplyDelta)] == ["Ninety ", "days."]
    assert isinstance(events[-1], ReplyCompleted)
    assert fin.completed == [RESULT]
    assert fin.stopped == []


async def test_user_cancel_keeps_partial_and_is_never_completed() -> None:
    fin = FakeFinalizer()
    cancellation = InMemoryCancellationRegistry()
    script = [AnswerDelta(f"w{i} ") for i in range(50)] + [AnswerCompleted(RESULT)]
    orchestrator = ScriptedOrchestrator(script, delay=0.01)
    seen: list[ReplyEvent] = []
    async for event in runner(orchestrator, fin, cancellation).run(cast(Any, None), STARTED):
        seen.append(event)
        if isinstance(event, ReplyDelta) and event.text == "w2 ":
            await cancellation.request(MID)
    assert isinstance(seen[-1], ReplyCancelled)
    assert fin.completed == []
    partial, status, code = fin.stopped[0]
    assert (status, code) == ("cancelled", "cancelled_by_user")
    assert partial.startswith("w0 w1 w2 ")
    deadline = asyncio.get_running_loop().time() + 2
    while not orchestrator.closed and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.05)
    assert orchestrator.closed  # generation stopped
    assert MID not in cancellation.requested  # flag cleared


async def test_model_failure_marks_failed() -> None:
    fin = FakeFinalizer()
    script = [AnswerDelta("Partial "), ServiceUnavailableError("down", code="llm_unavailable")]
    events = await events_of(
        runner(ScriptedOrchestrator(script), fin).run(cast(Any, None), STARTED)
    )
    failed = events[-1]
    assert isinstance(failed, ReplyFailed)
    assert failed.code == "llm_unavailable"
    assert fin.stopped == [("Partial ", "failed", "llm_unavailable")]


async def test_unexpected_error_is_generic() -> None:
    fin = FakeFinalizer()
    events = await events_of(
        runner(ScriptedOrchestrator([RuntimeError("secret detail")]), fin).run(
            cast(Any, None), STARTED
        )
    )
    failed = events[-1]
    assert isinstance(failed, ReplyFailed)
    assert failed.code == "internal_error"
    assert "secret" not in failed.detail


async def test_stream_ending_without_completion_fails() -> None:
    fin = FakeFinalizer()
    events = await events_of(
        runner(ScriptedOrchestrator([AnswerDelta("x")]), fin).run(cast(Any, None), STARTED)
    )
    assert isinstance(events[-1], ReplyFailed)
    assert fin.stopped[0][1:] == ("failed", "no_answer")


async def test_client_disconnect_keeps_generating() -> None:
    fin = FakeFinalizer()
    script = [AnswerDelta(f"w{i} ") for i in range(20)] + [AnswerCompleted(RESULT)]
    orchestrator = ScriptedOrchestrator(script, delay=0.01)
    stream = runner(orchestrator, fin).run(cast(Any, None), STARTED)
    async for event in stream:
        if isinstance(event, ReplyDelta):
            break
    await stream.aclose()  # browser refresh / navigation
    # Generation continues and finalizes in the background.
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        if fin.completed or fin.stopped:
            break
        await asyncio.sleep(0.05)
    assert fin.completed == [RESULT]
    assert fin.stopped == []
    assert orchestrator.closed


async def test_heartbeats_and_touches_while_model_is_silent() -> None:
    fin = FakeFinalizer()
    orchestrator = ScriptedOrchestrator([AnswerCompleted(RESULT)], delay=0.2)
    events = await events_of(
        runner(orchestrator, fin, heartbeat_seconds=0.05, touch_seconds=0.05).run(
            cast(Any, None), STARTED
        )
    )
    assert sum(isinstance(e, ReplyHeartbeat) for e in events) >= 2
    assert fin.touched >= 2
    assert isinstance(events[-1], ReplyCompleted)


async def test_completion_after_sweep_is_reported_as_interrupted() -> None:
    fin = FakeFinalizer(complete_returns=False)
    events = await events_of(
        runner(ScriptedOrchestrator([AnswerCompleted(RESULT)]), fin).run(cast(Any, None), STARTED)
    )
    failed = events[-1]
    assert isinstance(failed, ReplyFailed)
    assert failed.code == "reply_interrupted"


async def test_partial_text_is_saved_in_batches() -> None:
    fin = FakeFinalizer()
    script = [
        AnswerDelta("aaaa"),
        AnswerDelta("bbbb"),
        AnswerDelta("cccc"),
        AnswerCompleted(RESULT),
    ]
    events = await events_of(
        runner(ScriptedOrchestrator(script), fin, partial_save_chars=8).run(
            cast(Any, None), STARTED
        )
    )
    assert [e.text for e in events if isinstance(e, ReplyDelta)] == ["aaaa", "bbbb", "cccc"]
    # Mid-stream batch, then a full flush right before complete().
    assert fin.partials == ["aaaabbbb", "aaaabbbbcccc"]
    assert isinstance(events[-1], ReplyCompleted)


async def test_idle_timeout_fails_when_model_stalls() -> None:
    """Keep-alives alone must not leave an answer streaming forever."""
    fin = FakeFinalizer()
    # One delta, then hang until the consumer's idle timer fires.
    hang = asyncio.Event()

    class StallingOrchestrator:
        closed = False

        async def stream_prepared(self, prepared: Any) -> AsyncIterator[AnswerEvent]:
            try:
                yield AnswerDelta("Partial ")
                await hang.wait()
                yield AnswerCompleted(RESULT)
            finally:
                self.closed = True

    events = await events_of(
        runner(
            cast(Any, StallingOrchestrator()),
            fin,
            idle_timeout_seconds=0.15,
            heartbeat_seconds=0.05,
            cancel_poll_seconds=0.05,
        ).run(cast(Any, None), STARTED)
    )
    hang.set()
    failed = events[-1]
    assert isinstance(failed, ReplyFailed)
    assert failed.code == "llm_idle_timeout"
    assert fin.stopped == [("Partial ", "failed", "llm_idle_timeout")]
    assert sum(isinstance(e, ReplyHeartbeat) for e in events) >= 1


async def test_finalize_timeout_keeps_partial_and_ends_stream() -> None:
    class SlowComplete(FakeFinalizer):
        async def complete(self, message_id: uuid.UUID, result: RagAnswer) -> MessageInfo | None:
            await asyncio.sleep(30)
            return await super().complete(message_id, result)

    fin = SlowComplete()
    events = await events_of(
        runner(
            ScriptedOrchestrator([AnswerDelta("Almost "), AnswerCompleted(RESULT)]),
            fin,
            finalize_timeout_seconds=0.05,
        ).run(cast(Any, None), STARTED)
    )
    failed = events[-1]
    assert isinstance(failed, ReplyFailed)
    assert failed.code == "finalize_timeout"
    assert fin.completed == []
    assert fin.stopped[-1][1:] == ("failed", "finalize_timeout")


async def test_deltas_flow_even_when_partial_save_hangs() -> None:
    class BlockingFinalizer(FakeFinalizer):
        async def save_partial(self, message_id: uuid.UUID, partial: str) -> bool:
            await asyncio.sleep(30)
            return await super().save_partial(message_id, partial)

    fin = BlockingFinalizer()
    script = [
        AnswerDelta("aaaa"),
        AnswerDelta("bbbb"),
        AnswerCompleted(RESULT),
    ]
    events = await events_of(
        runner(
            ScriptedOrchestrator(script),
            fin,
            partial_save_chars=4,
            partial_save_timeout_seconds=0.05,
        ).run(cast(Any, None), STARTED)
    )
    assert [e.text for e in events if isinstance(e, ReplyDelta)] == ["aaaa", "bbbb"]
    assert isinstance(events[-1], ReplyCompleted)
