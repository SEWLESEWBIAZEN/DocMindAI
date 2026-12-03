"""JobDispatcher that publishes to the Celery queue."""

from __future__ import annotations

import asyncio
import logging
import uuid

from celery import Celery

logger = logging.getLogger(__name__)


class CeleryJobDispatcher:
    def __init__(self, app: Celery, *, task_name: str, queue: str) -> None:
        self._app = app
        self._task = task_name
        self._queue = queue

    async def dispatch(
        self,
        job_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID | None = None,
        countdown_seconds: int | None = None,
    ) -> bool:
        args = [str(job_id)] if workspace_id is None else [str(job_id), str(workspace_id)]
        try:
            await asyncio.to_thread(
                self._app.send_task,
                self._task,
                args=args,
                queue=self._queue,
                countdown=countdown_seconds,
            )
        except Exception:
            # The job row is durable; the sweeper will dispatch it again.
            logger.exception("Failed to publish processing job", extra={"job_id": str(job_id)})
            return False
        return True


class CelerySigningDispatch:
    """DocuMind Sign work for the worker (ADR 0041). Best effort: the outbox rows and the
    agreement's FINALIZING state are durable, and the signing sweep picks up anything a
    lost message missed."""

    def __init__(self, app: Celery, *, notify_task: str, finalize_task: str, queue: str) -> None:
        self._app = app
        self._notify = notify_task
        self._finalize = finalize_task
        self._queue = queue

    async def _send(self, task: str, args: list[str]) -> bool:
        try:
            await asyncio.to_thread(self._app.send_task, task, args=args, queue=self._queue)
        except Exception:
            logger.exception("Failed to queue signing work", extra={"task": task})
            return False
        return True

    async def notify(self, workspace_id: uuid.UUID) -> bool:
        return await self._send(self._notify, [str(workspace_id)])

    async def finalize(self, agreement_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
        return await self._send(self._finalize, [str(agreement_id), str(workspace_id)])
