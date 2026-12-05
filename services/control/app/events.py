"""In-process event bus for Server-Sent Events.

Every state change publishes one event. The UI subscribes to /events; a reconnecting
client sends Last-Event-ID and receives what it missed (from a bounded backlog).
Events are notifications only: the audit log, not this bus, is the record.

With a store, events are also written to SQLite, so the timeline a person sees ("what the
agent did") survives a restart of control. "audit_head" is a live hint only and is not kept.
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
TRANSIENT = {"audit_head"}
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
    def __init__(self, store: Any = None) -> None:
        self._store = store
        self._next = (store.last_event_id() if store else 0) + 1
        self._backlog: deque[Event] = deque(maxlen=BACKLOG)
        self._subscribers: set[asyncio.Queue[Event]] = set()

    def publish(self, type_: str, **data: Any) -> Event:
        now = time.time()
        if type_ in TRANSIENT:
            # not kept: carries the id of the last kept event, so a client's Last-Event-ID stays valid
            event = Event(self._next - 1, type_, now, data)
        elif self._store is not None:
            with self._store.db.transaction():
                event = Event(self._store.add_event(type_, now, data), type_, now, data)
            self._next = event.id + 1
        else:
            event = Event(self._next, type_, now, data)
            self._next += 1
            self._backlog.append(event)
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # a stuck client loses events, never blocks control
                self._subscribers.discard(q)
        return event

    def since(self, last_id: int) -> list[Event]:
        if self._store is not None:
            return [Event(r["id"], r["type"], r["ts"], json.loads(r["data"]))
                    for r in self._store.events_since(last_id, BACKLOG)]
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
