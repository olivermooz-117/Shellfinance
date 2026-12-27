"""Rate limiting and caching. Both fail open: a Redis outage must not stop logins."""
import redis
from flask import current_app

from app.observability import emit


def init_redis(app):
    url = app.config.get("REDIS_URL")
    app.extensions["redis"] = redis.from_url(
        url, decode_responses=True, socket_timeout=0.2, socket_connect_timeout=0.2
    ) if url else None


def safely(operation, default=None):
    client = current_app.extensions.get("redis")
    if client is None:
        return default
    try:
        return operation(client)
    except redis.RedisError as exc:
        emit("redis_error", {"RedisErrors": (1, "Count")}, error=type(exc).__name__)
        return default


def retry_after(key, limit, window):
    """Count one attempt. Return seconds to wait if over the limit, else None."""
    def operation(client):
        pipe = client.pipeline()
        pipe.set(key, 0, ex=window, nx=True)
        pipe.incr(key)
        pipe.ttl(key)
        _, count, ttl = pipe.execute()
        return max(ttl, 1) if count > limit else None

    return safely(operation)
