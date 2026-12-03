from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from collections.abc import AsyncIterator
from typing import Any, Protocol

from pydantic import BaseModel, Field

MAX_HISTORY = 500


class Event(BaseModel):
    seq: int
    run_id: str
    type: str
    ts: float = Field(default_factory=time.time)
    data: dict[str, Any] = Field(default_factory=dict)


class EventBus(Protocol):
    async def publish(self, run_id: str, event_type: str, data: dict[str, Any]) -> Event: ...

    async def history(self, run_id: str, after_seq: int = 0) -> list[Event]: ...

    def subscribe(self, run_id: str, after_seq: int = 0) -> AsyncIterator[Event]: ...


class InMemoryEventBus:
    """Process-local bus with replay buffer.

    Used for tests, single-process demos and as a degraded fallback when Redis is
    unreachable. Events are kept per run in a bounded deque so a reconnecting SSE
    client can resume with ``Last-Event-ID``.
    """

    def __init__(self) -> None:
        self._buffers: dict[str, deque[Event]] = {}
        self._seq: dict[str, int] = {}
        self._subscribers: dict[str, set[asyncio.Queue[Event]]] = {}
        self._lock = asyncio.Lock()

    async def publish(self, run_id: str, event_type: str, data: dict[str, Any]) -> Event:
        async with self._lock:
            seq = self._seq.get(run_id, 0) + 1
            self._seq[run_id] = seq
            event = Event(seq=seq, run_id=run_id, type=event_type, data=data)
            self._buffers.setdefault(run_id, deque(maxlen=MAX_HISTORY)).append(event)
            for queue in self._subscribers.get(run_id, set()):
                queue.put_nowait(event)
            return event

    async def history(self, run_id: str, after_seq: int = 0) -> list[Event]:
        async with self._lock:
            return [e for e in self._buffers.get(run_id, ()) if e.seq > after_seq]

    async def _stream(self, run_id: str, after_seq: int) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=1024)
        for event in await self.history(run_id, after_seq):
            yield event
            after_seq = event.seq
        self._subscribers.setdefault(run_id, set()).add(queue)
        try:
            while True:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                if event.seq <= after_seq:
                    continue
                after_seq = event.seq
                yield event
        except TimeoutError:
            return
        finally:
            subscribers = self._subscribers.get(run_id)
            if subscribers:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(run_id, None)

    def subscribe(self, run_id: str, after_seq: int = 0) -> AsyncIterator[Event]:
        return self._stream(run_id, after_seq)

    def clear(self) -> None:
        self._buffers.clear()
        self._seq.clear()


class RedisEventBus:
    """Redis-backed bus so API and worker processes can stream to the same client."""

    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis

        self._redis = aioredis.from_url(url, decode_responses=True)

    @staticmethod
    def _channel(run_id: str) -> str:
        return f"aesa:run:{run_id}"

    @staticmethod
    def _list(run_id: str) -> str:
        return f"aesa:run:{run_id}:history"

    async def publish(self, run_id: str, event_type: str, data: dict[str, Any]) -> Event:
        seq = int(await self._redis.incr(f"aesa:run:{run_id}:seq"))
        event = Event(seq=seq, run_id=run_id, type=event_type, data=data)
        payload = event.model_dump_json()
        pipe = self._redis.pipeline()
        pipe.rpush(self._list(run_id), payload)
        pipe.ltrim(self._list(run_id), -MAX_HISTORY, -1)
        pipe.expire(self._list(run_id), 86400)
        pipe.publish(self._channel(run_id), payload)
        await pipe.execute()
        return event

    async def history(self, run_id: str, after_seq: int = 0) -> list[Event]:
        raw = await self._redis.lrange(self._list(run_id), 0, -1)
        events = [Event.model_validate(json.loads(item)) for item in raw]
        return [event for event in events if event.seq > after_seq]

    async def _stream(self, run_id: str, after_seq: int) -> AsyncIterator[Event]:
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(self._channel(run_id))
        try:
            for event in await self.history(run_id, after_seq):
                yield event
                after_seq = event.seq
            while True:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=20.0)
                if message is None:
                    return
                event = Event.model_validate(json.loads(message["data"]))
                if event.seq <= after_seq:
                    continue
                after_seq = event.seq
                yield event
        finally:
            await pubsub.unsubscribe(self._channel(run_id))
            await pubsub.aclose()

    def subscribe(self, run_id: str, after_seq: int = 0) -> AsyncIterator[Event]:
        return self._stream(run_id, after_seq)

    async def close(self) -> None:
        await self._redis.aclose()


def build_event_bus(redis_url: str | None) -> EventBus:
    if redis_url:
        try:
            return RedisEventBus(redis_url)
        except Exception:  # noqa: BLE001 - fall back to the in-process bus
            return InMemoryEventBus()
    return InMemoryEventBus()
