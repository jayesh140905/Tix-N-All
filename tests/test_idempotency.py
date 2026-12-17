import asyncio
import os
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.models.booking import Booking

BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8000")


async def _create_event(client: httpx.AsyncClient, total_seats: int = 4) -> tuple[str, list[dict]]:
    resp = await client.post(
        "/events",
        json={
            "name": "Idempotency Test Event",
            "starts_at": "2027-08-01T19:00:00Z",
            "total_seats": total_seats,
        },
    )
    assert resp.status_code == 201, resp.text
    event_id = resp.json()["id"]
    seats = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
    return event_id, seats


@pytest.mark.asyncio
async def test_5_concurrent_confirms_same_idempotency_key() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=2)
        seat_id = seats[0]["id"]

        hold_resp = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"hold-{uuid4()}"},
            json={"user_id": "alice", "seat_ids": [seat_id]},
        )
        assert hold_resp.status_code == 201, hold_resp.text
        hold_id = hold_resp.json()["hold_id"]

        confirm_key = f"confirm-{uuid4()}"

        async def send_confirm() -> httpx.Response:
            return await client.post(
                f"/holds/{hold_id}/confirm",
                headers={"Idempotency-Key": confirm_key},
                json={"user_id": "alice"},
            )

        responses = await asyncio.gather(*(send_confirm() for _ in range(5)))

        assert all(r.status_code == 200 for r in responses), [r.status_code for r in responses]
        bodies = [r.json() for r in responses]
        first_body = bodies[0]
        assert all(b == first_body for b in bodies)

        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                count = (
                    await session.execute(
                        select(func.count()).select_from(Booking).where(Booking.hold_id == UUID(hold_id))
                    )
                ).scalar_one()
                assert count == 1
        finally:
            await engine.dispose()


@pytest.mark.asyncio
async def test_idempotency_key_replay_and_payload_mismatch() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=3)
        seat_a = seats[0]["id"]
        seat_b = seats[1]["id"]

        key = f"hold-replay-{uuid4()}"

        # First hold succeeds
        r1 = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": key},
            json={"user_id": "bob", "seat_ids": [seat_a]},
        )
        assert r1.status_code == 201, r1.text

        # Exact replay returns identical 201 response
        r2 = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": key},
            json={"user_id": "bob", "seat_ids": [seat_a]},
        )
        assert r2.status_code == 201
        assert r2.json() == r1.json()

        # Same key with different payload returns 422
        r3 = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": key},
            json={"user_id": "bob", "seat_ids": [seat_b]},
        )
        assert r3.status_code == 422


@pytest.mark.asyncio
async def test_missing_idempotency_key_rejected() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=1)
        resp = await client.post(
            f"/events/{event_id}/holds",
            json={"user_id": "charlie", "seat_ids": [seats[0]["id"]]},
        )
        assert resp.status_code == 422
