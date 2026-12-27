"""Time GET /api/summary with the cache cleared before each call, then warm.

Usage (API, Redis and worker running): python scripts/measure_summary.py
"""
import statistics
import time

import redis
import requests

API = "http://localhost:5000/api"
cache = redis.from_url("redis://localhost:6379/0")
session = requests.Session()
user = {"email": f"bench-{int(time.time())}@example.com", "password": "benchmark-password-123"}
session.post(f"{API}/auth/register", json=user).raise_for_status()
csrf = {"X-CSRF-TOKEN": session.cookies["csrf_access_token"]}
for number in range(20):
    session.post(f"{API}/accounts", headers=csrf, json={
        "name": f"Account {number}", "account_type": "bank", "opening_balance": "100",
    }).raise_for_status()
time.sleep(3)


def timed(clear):
    samples = []
    for _ in range(300):
        if clear:
            for key in cache.scan_iter("summary:*"):
                cache.delete(key)
        start = time.perf_counter()
        response = session.get(f"{API}/summary")
        samples.append((time.perf_counter() - start) * 1000)
        assert response.headers["X-Cache"] == ("MISS" if clear else "HIT")
    samples.sort()
    return f"median {statistics.median(samples):.2f} ms, p95 {samples[284]:.2f} ms"


print("uncached:", timed(True))
print("cached:  ", timed(False))
