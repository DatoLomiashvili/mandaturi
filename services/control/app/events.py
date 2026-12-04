"""In-process event bus for Server-Sent Events.

Every state change publishes one event. The UI subscribes to /events; a reconnecting
client sends Last-Event-ID and receives what it missed (from a bounded backlog).
Events are notifications only: the audit log, not this bus, is the record.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

BACKLOG = 1000
HEARTBEAT_SECONDS = 15


@dataclass(frozen=True)
class Event:
    id: int
    type: str
    ts: float
    data: dict[str, Any]

    def sse(self) -> str:
        payload = json.dumps({"id": self.id, "type": self.type, "ts": self.ts, "data": self.data}, ensure_ascii=False)
        # No "event:" line: browsers' EventSource.onmessage then receives every type,
        # and the type travels inside the JSON payload.
        return f"id: {self.id}\ndata: {payload}\n\n"


class EventBus:
    def __init__(self) -> None:
        self._next = 1
        self._backlog: deque[Event] = deque(maxlen=BACKLOG)
        self._subscribers: set[asyncio.Queue[Event]] = set()

    def publish(self, type_: str, **data: Any) -> Event:
        event = Event(self._next, type_, time.time(), data)
        self._next += 1
        self._backlog.append(event)
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # a stuck client loses events, never blocks control
                self._subscribers.discard(q)
        return event

    def since(self, last_id: int) -> list[Event]:
        return [e for e in self._backlog if e.id > last_id]

    async def stream(self, last_id: int = 0) -> AsyncIterator[str]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=500)
        self._subscribers.add(queue)
        try:
            yield "retry: 2000\n\n"
            for e in self.since(last_id):
                yield e.sse()
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield event.sse()
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            self._subscribers.discard(queue)
