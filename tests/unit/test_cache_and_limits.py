from app.cache import TTLCache
from app.middleware import SlidingWindowLimiter


def test_cache_expires_and_evicts_least_recently_used():
    now = [0.0]
    cache = TTLCache[str](60, 2, clock=lambda: now[0])
    cache.set("a", "one", generation=0)
    cache.set("b", "two", generation=0)
    assert cache.get("a") == "one"
    cache.set("c", "three", generation=0)
    assert cache.get("b") is None
    now[0] = 60
    assert cache.get("a") is None


def test_write_invalidation_rejects_an_older_inflight_query():
    cache = TTLCache[str](60, 2)
    generation = cache.generation
    cache.clear()
    cache.set("top", "stale", generation=generation)
    assert cache.get("top") is None


def test_sliding_window_and_bounded_client_state():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 60, max_clients=1, clock=lambda: now[0])
    assert limiter.retry_after("a") == 0
    assert limiter.retry_after("a") == 0
    assert limiter.retry_after("a") == 60
    assert limiter.retry_after("b") == 60
    now[0] = 60
    assert limiter.retry_after("b") == 0


def test_disabled_limiter_does_not_track_clients():
    limiter = SlidingWindowLimiter(0, 60)
    for _ in range(10):
        assert limiter.retry_after("a") == 0
    assert not limiter._clients
