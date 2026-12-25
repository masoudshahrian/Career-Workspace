"""Redis wakeup queue. PostgreSQL is the durable job state; queue messages are hints."""

from __future__ import annotations

import logging

import redis

logger = logging.getLogger(__name__)


class RedisJobQueue:
    def __init__(self, client: redis.Redis, *, prefix: str = "careerpilot") -> None:
        self._client = client
        self._prefix = prefix
        self._key = f"{prefix}:queue"

    @classmethod
    def from_url(cls, url: str, *, prefix: str = "careerpilot") -> "RedisJobQueue":
        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=3,
            socket_connect_timeout=3,
            health_check_interval=30,
        )
        return cls(client, prefix=prefix)

    @property
    def key(self) -> str:
        return self._key

    def enqueue(self, run_id: str) -> None:
        self._client.rpush(self._key, str(run_id))

    def pop(self, timeout: float = 1.0) -> str | None:
        result = self._client.blpop(self._key, timeout=max(0.1, float(timeout)))
        if result is None:
            return None
        _key, value = result
        return value

    def clear(self) -> None:
        self._client.delete(self._key)

    def ping(self) -> bool:
        return bool(self._client.ping())

    def rate_limit_hit(self, key: str, *, window_seconds: int = 60) -> int | None:
        """Increment a fixed-window rate-limit counter in Redis (fail-open on caller error)."""

        counter_key = f"{self._prefix}:rate:{key}"
        count = int(self._client.incr(counter_key))
        if count == 1:
            self._client.expire(counter_key, max(1, int(window_seconds)))
        return count
