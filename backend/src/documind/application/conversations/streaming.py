"""Runs one answer from the model to the database, as a stream of events.

Generation is owned by a background ``ReplyJob`` that outlives any single HTTP
subscriber. Browser refresh or navigation only drops the SSE subscription;
the model keeps running and finalizes the message. Only an explicit cancel
(``POST …/cancel`` → Redis flag), a model/pipeline failure, or process death
(stale sweeper) ends the job early.

Subscribers receive the same event types as before. Disconnecting a subscriber
never marks the answer ``client_disconnected``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field

import anyio

from documind.application.ai.metering import usage_source
from documind.application.conversations.finalizer import ReplyFinalizer
from documind.application.conversations.views import MessageInfo
from documind.application.ports import CancellationRegistry
from documind.application.rag.orchestrator import (
    AnswerCompleted,
    AnswerDelta,
    AnswerEvent,
    PreparedAnswer,
    RAGOrchestrator,
)
from documind.domain.errors import DomainError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ReplyStarted:
    user_message: MessageInfo | None  # None when regenerating
    assistant_message: MessageInfo


@dataclass(frozen=True, slots=True)
class ReplyDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ReplyHeartbeat:
    pass


@dataclass(frozen=True, slots=True)
class ReplyCompleted:
    message: MessageInfo


@dataclass(frozen=True, slots=True)
class ReplyCancelled:
    message: MessageInfo | None


@dataclass(frozen=True, slots=True)
class ReplyFailed:
    message: MessageInfo | None
    code: str
    detail: str


ReplyEvent = (
    ReplyStarted | ReplyDelta | ReplyHeartbeat | ReplyCompleted | ReplyCancelled | ReplyFailed
)


@dataclass(frozen=True, slots=True)
class StreamOptions:
    heartbeat_seconds: float = 15.0
    cancel_poll_seconds: float = 0.5
    touch_seconds: float = 30.0
    partial_save_chars: int = 240
    # Max silence from the model (no delta/completion) before we fail the answer.
    # Keep-alive heartbeats alone must not keep "writing…" forever.
    idle_timeout_seconds: float = 90.0
    partial_save_timeout_seconds: float = 5.0
    # Final DB write after the model finishes; must not leave "writing…" hanging.
    finalize_timeout_seconds: float = 30.0


@dataclass(frozen=True, slots=True)
class _Failure:
    error: BaseException


_DONE = object()
_TERMINAL = (ReplyCompleted, ReplyCancelled, ReplyFailed)


class ReplyJob:
    """One in-flight answer. Subscribers attach/detach without stopping it."""

    def __init__(
        self,
        *,
        message_id: uuid.UUID,
        orchestrator: RAGOrchestrator,
        finalizer: ReplyFinalizer,
        cancellation: CancellationRegistry,
        options: StreamOptions,
        started: ReplyStarted,
        prepared: PreparedAnswer,
    ) -> None:
        self.message_id = message_id
        self._orchestrator = orchestrator
        self._finalizer = finalizer
        self._cancellation = cancellation
        self._options = options
        self._started = started
        self._prepared = prepared
        self._history: list[ReplyEvent] = []
        self._queues: list[asyncio.Queue[ReplyEvent | None]] = []
        self._done = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name=f"answer-{self.message_id}")

    async def subscribe(self, *, include_started: bool = True) -> AsyncGenerator[ReplyEvent]:
        """Yield events for one SSE client. Closing this generator does not stop the job."""
        queue: asyncio.Queue[ReplyEvent | None] = asyncio.Queue()
        async with self._lock:
            snapshot = list(self._history)
            if not self._done.is_set():
                self._queues.append(queue)
        try:
            for event in snapshot:
                if isinstance(event, ReplyStarted) and not include_started:
                    continue
                yield event
                if isinstance(event, _TERMINAL):
                    return
            if self._done.is_set():
                return
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item
                if isinstance(item, _TERMINAL):
                    return
        finally:
            async with self._lock:
                with contextlib.suppress(ValueError):
                    self._queues.remove(queue)

    async def _publish(self, event: ReplyEvent) -> None:
        async with self._lock:
            self._history.append(event)
            queues = list(self._queues)
        for queue in queues:
            await queue.put(event)

    async def _run(self) -> None:
        message_id = self.message_id
        queue: asyncio.Queue[object] = asyncio.Queue()

        async def produce() -> None:
            try:
                with usage_source("message", message_id):
                    events: AsyncIterator[AnswerEvent] = self._orchestrator.stream_prepared(
                        self._prepared
                    )
                    async for event in events:
                        await queue.put(event)
                await queue.put(_DONE)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                await queue.put(_Failure(exc))

        producer = asyncio.create_task(produce(), name=f"answer-llm-{message_id}")
        partial: list[str] = []
        saved_len = 0
        finished = False
        loop = asyncio.get_running_loop()
        opts = self._options
        last_event = last_poll = last_touch = last_progress = loop.time()
        try:
            await self._publish(self._started)
            while True:
                timeout = max(0.0, min(opts.cancel_poll_seconds, opts.heartbeat_seconds))
                try:
                    item: object | None = await asyncio.wait_for(queue.get(), timeout)
                except TimeoutError:
                    item = None
                now = loop.time()
                if now - last_poll >= opts.cancel_poll_seconds:
                    last_poll = now
                    if await self._cancellation.is_requested(message_id):
                        finished = True
                        message = await self._stop(
                            message_id, partial, "cancelled", "cancelled_by_user"
                        )
                        await self._publish(ReplyCancelled(message))
                        return
                if now - last_touch >= opts.touch_seconds:
                    last_touch = now
                    await self._finalizer.touch(message_id)
                    text = "".join(partial)
                    if len(text) > saved_len:
                        saved_len = await self._save_partial(message_id, text, saved_len)
                if item is None:
                    if now - last_progress >= opts.idle_timeout_seconds:
                        finished = True
                        message = await self._stop(
                            message_id, partial, "failed", "llm_idle_timeout"
                        )
                        await self._publish(
                            ReplyFailed(
                                message,
                                "llm_idle_timeout",
                                "The answer stopped arriving. Please try again.",
                            )
                        )
                        return
                    if now - last_event >= opts.heartbeat_seconds:
                        last_event = now
                        await self._publish(ReplyHeartbeat())
                    continue
                last_event = now
                if isinstance(item, AnswerDelta):
                    last_progress = now
                    partial.append(item.text)
                    # Publish first so a slow/hung DB write cannot freeze the caret.
                    await self._publish(ReplyDelta(item.text))
                    text = "".join(partial)
                    if len(text) - saved_len >= opts.partial_save_chars:
                        saved_len = await self._save_partial(message_id, text, saved_len)
                elif isinstance(item, AnswerCompleted):
                    finished = True
                    # Flush the full draft before the heavier complete() write so a
                    # refresh/poll can already show the finished text.
                    draft = "".join(partial) or item.result.answer
                    if draft:
                        await self._save_partial(message_id, draft, saved_len)
                    completed: MessageInfo | None = None
                    with anyio.CancelScope(shield=True):
                        try:
                            completed = await asyncio.wait_for(
                                self._finalizer.complete(message_id, item.result),
                                timeout=opts.finalize_timeout_seconds,
                            )
                        except TimeoutError:
                            logger.error(
                                "finalizing answer timed out for message %s", message_id
                            )
                            completed = None
                            message = await self._stop(
                                message_id, [draft], "failed", "finalize_timeout"
                            )
                            await self._publish(
                                ReplyFailed(
                                    message,
                                    "finalize_timeout",
                                    "The answer was generated but could not be saved in time. Please try again.",
                                )
                            )
                            return
                    if completed is None:
                        await self._publish(
                            ReplyFailed(
                                None,
                                "reply_interrupted",
                                "The answer was interrupted. Please ask again.",
                            )
                        )
                    else:
                        await self._publish(ReplyCompleted(completed))
                    return
                elif isinstance(item, _Failure):
                    finished = True
                    code, detail = self._describe(item.error)
                    message = await self._stop(message_id, partial, "failed", code)
                    await self._publish(ReplyFailed(message, code, detail))
                    return
                else:
                    finished = True
                    message = await self._stop(message_id, partial, "failed", "no_answer")
                    await self._publish(
                        ReplyFailed(message, "no_answer", "No answer was produced.")
                    )
                    return
        finally:
            producer.cancel()
            with anyio.CancelScope(shield=True):
                with contextlib.suppress(BaseException):
                    await producer
                if not finished:
                    # Owner task torn down (process shutdown) — not a browser refresh.
                    try:
                        await self._finalizer.stop(
                            message_id,
                            "".join(partial),
                            status="cancelled",
                            error_code="client_disconnected",
                        )
                    except Exception:
                        logger.exception("could not record an interrupted answer")
                await self._cancellation.clear(message_id)
                self._done.set()
                async with self._lock:
                    queues = list(self._queues)
                    self._queues.clear()
                for q in queues:
                    await q.put(None)

    async def _save_partial(self, message_id: uuid.UUID, text: str, saved_len: int) -> int:
        """Best-effort batch persist. Never blocks the live stream for long."""
        try:
            await asyncio.wait_for(
                self._finalizer.save_partial(message_id, text),
                timeout=self._options.partial_save_timeout_seconds,
            )
            return len(text)
        except TimeoutError:
            logger.warning("partial save timed out for message %s", message_id)
            return saved_len
        except Exception:
            logger.exception("partial save failed for message %s", message_id)
            return saved_len

    async def _stop(
        self, message_id: uuid.UUID, partial: list[str], status: str, code: str
    ) -> MessageInfo | None:
        message: MessageInfo | None = None
        with anyio.CancelScope(shield=True):
            message = await self._finalizer.stop(
                message_id, "".join(partial), status=status, error_code=code
            )
        return message

    @staticmethod
    def _describe(error: BaseException) -> tuple[str, str]:
        if isinstance(error, DomainError):
            return error.code, error.message
        logger.error("answer generation failed", exc_info=error)
        return "internal_error", "Something went wrong while answering. Please try again."


@dataclass
class ReplyRunner:
    """Starts background answer jobs and hands subscribers their event streams."""

    orchestrator: RAGOrchestrator
    finalizer: ReplyFinalizer
    cancellation: CancellationRegistry
    options: StreamOptions
    _jobs: dict[uuid.UUID, ReplyJob] = field(default_factory=dict)

    def run(
        self, prepared: PreparedAnswer, started: ReplyStarted
    ) -> AsyncGenerator[ReplyEvent]:
        """Start generation in the background and subscribe this caller to it."""
        job = ReplyJob(
            message_id=started.assistant_message.id,
            orchestrator=self.orchestrator,
            finalizer=self.finalizer,
            cancellation=self.cancellation,
            options=self.options,
            started=started,
            prepared=prepared,
        )
        self._jobs[job.message_id] = job
        job.start()

        async def events() -> AsyncGenerator[ReplyEvent]:
            try:
                async for event in job.subscribe(include_started=True):
                    yield event
            finally:
                # Drop the registry entry once the job has finished; keep it while
                # streaming so a same-process reconnect can attach without DB polling.
                if job.done:
                    self._jobs.pop(job.message_id, None)

        return events()

    def local_job(self, message_id: uuid.UUID) -> ReplyJob | None:
        job = self._jobs.get(message_id)
        if job is None or job.done:
            if job is not None:
                self._jobs.pop(message_id, None)
            return None
        return job
