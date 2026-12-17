import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis

from app.core.config import settings

BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8000")


async def _create_event(client: httpx.AsyncClient, total_seats: int = 50) -> str:
    resp = await client.post(
        "/events",
        json={
            "name": "Stampede Test Event",
            "starts_at": "2027-09-01T19:00:00Z",
            "total_seats": total_seats,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_200_concurrent_seat_reads_singleflight_queries_db_once() -> None:
    limits = httpx.Limits(max_connections=220, max_keepalive_connections=220)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0, limits=limits) as client:
            event_id = await _create_event(client, total_seats=50)

            # Flush Redis so the cache is guaranteed cold
            await redis.flushdb()

            before = (await client.get("/cache/stats")).json()

            responses = await asyncio.gather(
                *(client.get(f"/events/{event_id}/seats") for _ in range(200))
            )

            assert all(r.status_code == 200 for r in responses)
            assert all(len(r.json()["seats"]) == 50 for r in responses)

            after = (await client.get("/cache/stats")).json()
            db_reads_delta = after["db_seat_reads"] - before["db_seat_reads"]
            assert db_reads_delta == 1, (
                f"Expected PostgreSQL to be queried exactly once under 200 concurrent GETs, "
                f"got {db_reads_delta} (before={before}, after={after})"
            )
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_cache_hit_and_invalidation_on_hold_and_release() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id = await _create_event(client, total_seats=3)

        # 1. Cold read populates Redis
        first_resp = await client.get(f"/events/{event_id}/seats")
        assert first_resp.status_code == 200
        seat_id = first_resp.json()["seats"][0]["id"]

        stats_after_first = (await client.get("/cache/stats")).json()

        # 2. Second read hits Redis (no DB read)
        second_resp = await client.get(f"/events/{event_id}/seats")
        assert second_resp.status_code == 200
        stats_after_second = (await client.get("/cache/stats")).json()
        assert stats_after_second["db_seat_reads"] == stats_after_first["db_seat_reads"]
        assert stats_after_second["cache_hits"] >= stats_after_first["cache_hits"] + 1

        # 3. Hold invalidates cache -> next read sees HELD
        hold_resp = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"cache-hold-{uuid4()}"},
            json={"user_id": "alice", "seat_ids": [seat_id]},
        )
        assert hold_resp.status_code == 201
        hold_id = hold_resp.json()["hold_id"]

        seats_after_hold = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        held_seat = next(s for s in seats_after_hold if s["id"] == seat_id)
        assert held_seat["status"] == "HELD"

        # 4. Release invalidates cache -> next read sees AVAILABLE
        rel_resp = await client.delete(f"/holds/{hold_id}")
        assert rel_resp.status_code == 200

        seats_after_release = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        released_seat = next(s for s in seats_after_release if s["id"] == seat_id)
        assert released_seat["status"] == "AVAILABLE"
