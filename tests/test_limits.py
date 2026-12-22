from runbook_assistant.limits import RateLimiter, TTLCache


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_rate_limit_is_per_key_and_refills():
    clock = Clock()
    limiter = RateLimiter(per_minute=3, clock=clock)
    assert [limiter.allow("a")[0] for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("b")[0]
    allowed, wait = limiter.allow("a")
    assert not allowed and 19 < wait <= 20
    clock.now += 20
    assert limiter.allow("a")[0] and not limiter.allow("a")[0]


def test_cache_expires_and_evicts_least_recently_used():
    clock = Clock()
    cache = TTLCache(size=2, ttl_s=10, clock=clock)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.get("a") == 1
    cache.put("c", 3)  # evicts b, the least recently used
    assert cache.get("b") is None and cache.get("a") == 1 and cache.get("c") == 3
    clock.now += 11
    assert cache.get("a") is None


def test_cache_of_size_zero_stores_nothing():
    cache = TTLCache(size=0, ttl_s=10)
    cache.put("a", 1)
    assert cache.get("a") is None
