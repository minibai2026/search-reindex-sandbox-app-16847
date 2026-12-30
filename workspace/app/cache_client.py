"""Live Redis access for the version-namespaced query cache.

The compose stack runs a real Redis 7.2 service beside the
application. When REDIS_HOST is present this module talks to it
over TCP through the redis-py client: ping for health, setex with
a bounded TTL for cached search answers, get for reads, sadd to
register the live key set of a namespace, and delete when a
namespace is invalidated. Every client is closed in a finally
block so connections never leak across requests.

When REDIS_HOST is absent, a small in-process store with the same
method shapes serves local unit runs. That fallback exists only
for runs without service environment variables; the live stack
always takes the TCP path, and the health payload says which path
served the call so the two can never be confused.
"""
import json
import os
import time

import redis

CLIENT_NAME = "redis.Redis"
DEFAULT_PORT = 6379
DEFAULT_TTL_SECONDS = 300
KEYSET_SUFFIX = ":keys"


def settings(environment=None):
    """Cache connection settings from the environment."""
    env = os.environ if environment is None else environment
    host = env.get("REDIS_HOST") or env.get("SEARCH_CACHE_HOST") or ""
    return {
        "client": CLIENT_NAME,
        "configured": bool(host),
        "host": host,
        "port": int(env.get("REDIS_PORT")
                    or env.get("SEARCH_CACHE_PORT") or DEFAULT_PORT),
        "db": int(env.get("REDIS_DB") or 0),
    }


def connect(environment=None):
    """Open one real redis-py client bound to the TCP service."""
    cfg = settings(environment)
    if not cfg["configured"]:
        raise RuntimeError("REDIS_HOST is not configured")
    return redis.Redis(
        host=cfg["host"],
        port=cfg["port"],
        db=cfg["db"],
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
    )


def health(environment=None):
    """Probe the cache with PING when REDIS_HOST is configured."""
    cfg = settings(environment)
    if not cfg["configured"]:
        return {"configured": False, "ok": None, "client": CLIENT_NAME}
    client = connect(environment)
    try:
        return {"configured": True, "ok": bool(client.ping()),
                "client": CLIENT_NAME, "host": cfg["host"]}
    finally:
        client.close()


class MemoryCache:
    """In-process stand-in used only without REDIS_HOST.

    Mirrors the small command surface the application uses, with
    TTL expiry measured on a monotonic clock, so offline unit runs
    observe the same key, TTL and key-set behaviour shapes.
    """

    def __init__(self):
        self._values = {}
        self._expiry = {}
        self._sets = {}

    def ping(self):
        return True

    def setex(self, key, ttl_seconds, value):
        self._values[key] = value
        self._expiry[key] = time.monotonic() + ttl_seconds
        return True

    def get(self, key):
        deadline = self._expiry.get(key)
        if deadline is not None and deadline <= time.monotonic():
            self._values.pop(key, None)
            self._expiry.pop(key, None)
            return None
        return self._values.get(key)

    def ttl(self, key):
        deadline = self._expiry.get(key)
        if deadline is None:
            return -1 if key in self._values else -2
        return max(0, int(deadline - time.monotonic()))

    def sadd(self, key, member):
        bucket = self._sets.setdefault(key, set())
        before = len(bucket)
        bucket.add(member)
        return len(bucket) - before

    def smembers(self, key):
        return set(self._sets.get(key, set()))

    def delete(self, *keys):
        removed = 0
        for key in keys:
            if self._values.pop(key, None) is not None:
                removed += 1
            self._expiry.pop(key, None)
            if self._sets.pop(key, None) is not None:
                removed += 1
        return removed

    def close(self):
        return None


_MEMORY = MemoryCache()


def _client(environment=None):
    if settings(environment)["configured"]:
        return connect(environment), True
    return _MEMORY, False


def cache_search_result(key, payload, ttl_seconds=DEFAULT_TTL_SECONDS,
                        environment=None):
    """Store one search answer under its namespaced key.

    The current value is read first and the write is skipped when
    the stored payload already matches, so repeated identical
    queries do not rewrite the cache. The key is registered in
    the namespace key set either way, which is what namespace
    invalidation walks later.
    """
    client, live = _client(environment)
    try:
        encoded = json.dumps(payload, sort_keys=True)
        existing = client.get(key)
        wrote = False
        if existing != encoded:
            client.setex(key, ttl_seconds, encoded)
            wrote = True
        parts = key.split(":")
        namespace = parts[1] if parts[0] == "search" and len(parts) > 1 \
            else parts[0]
        client.sadd("search:" + namespace + KEYSET_SUFFIX, key)
        return {"configured": live, "key": key, "wrote": wrote,
                "ttl_seconds": ttl_seconds}
    finally:
        if live:
            client.close()


def read_search_result(key, environment=None):
    """Read one cached search answer, or None on a miss."""
    client, live = _client(environment)
    try:
        raw = client.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    finally:
        if live:
            client.close()


def invalidate_namespace(version, environment=None):
    """Delete every registered key of one cache namespace."""
    client, live = _client(environment)
    try:
        keyset = "search:v{}:keys".format(version)
        members = sorted(client.smembers(keyset))
        removed = 0
        if members:
            removed = int(client.delete(*members))
        client.delete(keyset)
        return {"configured": live, "namespace": "v{}".format(version),
                "keys": members, "removed": removed}
    finally:
        if live:
            client.close()


def probe(environment=None):
    """Round-trip one probe key through setex, get and delete."""
    client, live = _client(environment)
    key = "search:probe:roundtrip"
    try:
        pong = bool(client.ping())
        client.setex(key, 30, "ok")
        value = client.get(key)
        ttl = int(client.ttl(key))
        client.sadd("search:probe:keys", key)
        members = sorted(client.smembers("search:probe:keys"))
        removed = int(client.delete(key))
        client.delete("search:probe:keys")
        return {"configured": live, "ping": pong, "value": value,
                "ttl": ttl, "members": members, "removed": removed}
    finally:
        if live:
            client.close()
