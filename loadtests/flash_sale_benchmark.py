"""Reproducible flash-sale load test (80% reads, 20% holds/confirms).

Usage:
    python loadtests/flash_sale_benchmark.py --base-url http://localhost:8000 --concurrency 40 --duration 8 --seats 50
"""
import argparse
import asyncio
import random
import statistics
import time
from uuid import uuid4

import httpx


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return sorted_values[idx]


async def run_benchmark(base_url: str, concurrency: int, duration: float, total_seats: int) -> None:
    limits = httpx.Limits(max_connections=concurrency + 20, max_keepalive_connections=concurrency + 20)
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, limits=limits) as client:
        health = (await client.get("/health")).json()
        strategy = health.get("lock_strategy", "unknown")

        ev_resp = await client.post(
            "/events",
            json={
                "name": f"Flash Sale Benchmark ({strategy})",
                "starts_at": "2027-11-01T19:00:00Z",
                "total_seats": total_seats,
            },
        )
        ev_resp.raise_for_status()
        event_id = ev_resp.json()["id"]
        seats = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        seat_ids = [s["id"] for s in seats]

        latencies_ms: list[float] = []
        counts = {
            "reads_ok": 0,
            "holds_ok": 0,
            "holds_conflict": 0,
            "confirms_ok": 0,
            "errors_5xx": 0,
            "other_errors": 0,
        }

        stop_at = time.perf_counter() + duration

        async def worker(worker_id: int) -> None:
            rng = random.Random(worker_id + 42)
            while time.perf_counter() < stop_at:
                is_read = rng.random() < 0.80
                t0 = time.perf_counter()
                try:
                    if is_read:
                        resp = await client.get(f"/events/{event_id}/seats")
                        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                        if resp.status_code == 200:
                            counts["reads_ok"] += 1
                        elif resp.status_code >= 500:
                            counts["errors_5xx"] += 1
                        else:
                            counts["other_errors"] += 1
                    else:
                        # Contended seat selection: pick from the first 20 hot seats
                        hot_seat = rng.choice(seat_ids[: min(20, len(seat_ids))])
                        user_id = f"bench-user-{worker_id}-{rng.randint(1, 100000)}"
                        resp = await client.post(
                            f"/events/{event_id}/holds",
                            headers={"Idempotency-Key": f"bench-hold-{uuid4()}"},
                            json={"user_id": user_id, "seat_ids": [hot_seat], "ttl_seconds": 5},
                        )
                        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                        if resp.status_code == 201:
                            counts["holds_ok"] += 1
                            hold_id = resp.json()["hold_id"]
                            t1 = time.perf_counter()
                            c_resp = await client.post(
                                f"/holds/{hold_id}/confirm",
                                headers={"Idempotency-Key": f"bench-confirm-{uuid4()}"},
                                json={"user_id": user_id},
                            )
                            latencies_ms.append((time.perf_counter() - t1) * 1000.0)
                            if c_resp.status_code == 200:
                                counts["confirms_ok"] += 1
                            elif c_resp.status_code >= 500:
                                counts["errors_5xx"] += 1
                        elif resp.status_code == 409:
                            counts["holds_conflict"] += 1
                        elif resp.status_code >= 500:
                            counts["errors_5xx"] += 1
                        else:
                            counts["other_errors"] += 1
                except Exception:
                    counts["other_errors"] += 1

        t_start = time.perf_counter()
        await asyncio.gather(*(worker(i) for i in range(concurrency)))
        elapsed = time.perf_counter() - t_start

        total_reqs = len(latencies_ms)
        rps = total_reqs / elapsed if elapsed > 0 else 0.0
        sorted_lat = sorted(latencies_ms)
        p50 = percentile(sorted_lat, 50)
        p95 = percentile(sorted_lat, 95)
        p99 = percentile(sorted_lat, 99)
        mean_ms = statistics.fmean(sorted_lat) if sorted_lat else 0.0
        err_rate = ((counts["errors_5xx"] + counts["other_errors"]) / total_reqs * 100.0) if total_reqs else 0.0

        print(f"=== Benchmark Result: {strategy} ===")
        print(f"Requests: {total_reqs} in {elapsed:.2f}s | RPS: {rps:.1f}")
        print(f"Latency (ms): mean={mean_ms:.1f} | p50={p50:.1f} | p95={p95:.1f} | p99={p99:.1f}")
        print(
            f"Breakdown: reads_ok={counts['reads_ok']}, holds_ok={counts['holds_ok']}, "
            f"holds_conflict={counts['holds_conflict']}, confirms_ok={counts['confirms_ok']}, "
            f"5xx={counts['errors_5xx']}, other_err={counts['other_errors']} ({err_rate:.2f}%)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="TixEngine flash-sale benchmark")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--concurrency", type=int, default=40)
    parser.add_argument("--duration", type=float, default=8.0)
    parser.add_argument("--seats", type=int, default=50)
    args = parser.parse_args()
    asyncio.run(run_benchmark(args.base_url, args.concurrency, args.duration, args.seats))


if __name__ == "__main__":
    main()
