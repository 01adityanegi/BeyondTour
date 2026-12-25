"""Lightweight concurrent load tester for BeyondTour staging.

Usage:
  python scripts/load_test.py --base-url https://staging.beyondtour.example --concurrency 20 --requests 200
"""
import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

ENDPOINTS = [
    '/health/live',
    '/health/ready',
    '/destinations/',
    '/hotels/',
    '/guides/',
    '/taxis/',
    '/community/?format=json&limit=12',
]


def _hit(session: requests.Session, base_url: str, path: str) -> tuple[str, int, float]:
    t0 = time.perf_counter()
    try:
        r = session.get(f"{base_url.rstrip('/')}{path}", timeout=(2.0, 8.0))
        return path, r.status_code, (time.perf_counter() - t0) * 1000
    except requests.RequestException:
        return path, 0, (time.perf_counter() - t0) * 1000


def run_load_test(base_url: str, concurrency: int, total_requests: int) -> None:
    latencies = []
    errors = 0
    with requests.Session() as sess, ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [
            pool.submit(_hit, sess, base_url, ENDPOINTS[i % len(ENDPOINTS)])
            for i in range(total_requests)
        ]
        for fut in as_completed(futures):
            _path, status, ms = fut.result()
            latencies.append(ms)
            if status == 0 or status >= 500:
                errors += 1

    latencies.sort()
    p50 = statistics.median(latencies)
    p95 = latencies[int(len(latencies) * 0.95) - 1]
    p99 = latencies[int(len(latencies) * 0.99) - 1]
    print(f'Requests: {total_requests} | Concurrency: {concurrency} | 5xx/Net Errors: {errors}')
    print(f'Latency (ms) -> p50: {p50:.1f} | p95: {p95:.1f} | p99: {p99:.1f}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='BeyondTour Staging Load Tester')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--concurrency', type=int, default=15)
    parser.add_argument('--requests', type=int, default=150)
    args = parser.parse_args()
    run_load_test(args.base_url, args.concurrency, args.requests)
