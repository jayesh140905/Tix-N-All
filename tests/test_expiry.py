import asyncio
import os
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.seat import Seat, SeatStatus
from app.services.expiry_worker import cleanup_expired_holds_batch

BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8000")


async def _create_event(client: httpx.AsyncClient, total_seats: int = 3) -> tuple[str, list[dict]]:
    resp = await client.post(
        "/events",
        json={
            "name": "Expiry Test Event",
            "starts_at": "2027-07-01T19:00:00Z",
            "total_seats": total_seats,
        },
    )
    assert resp.status_code == 201, resp.text
    event_id = resp.json()["id"]

    seats_resp = await client.get(f"/events/{event_id}/seats")
    assert seats_resp.status_code == 200, seats_resp.text
    return event_id, seats_resp.json()["seats"]


@pytest.mark.asyncio
async def test_expired_hold_rebooked_by_second_user() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=2)
        seat_id = seats[0]["id"]

        # 1. User 1 holds the seat with a 2-second TTL
        hold1 = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"exp-hold1-{uuid4()}"},
            json={"user_id": "user-1", "seat_ids": [seat_id], "ttl_seconds": 2},
        )
        assert hold1.status_code == 201, hold1.text
        hold1_id = hold1.json()["hold_id"]

        # 2. While active, User 2 gets 409 Conflict
        blocked = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"exp-blocked-{uuid4()}"},
            json={"user_id": "user-2", "seat_ids": [seat_id]},
        )
        assert blocked.status_code == 409

        # 3. Wait 3 seconds for the 2-second hold to expire
        await asyncio.sleep(3)

        # 4. Lazy expiration: GET /seats immediately reports AVAILABLE
        seats_after = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        target_after = next(s for s in seats_after if s["id"] == seat_id)
        assert target_after["status"] == "AVAILABLE"
        assert target_after["hold_id"] is None

        # 5. User 1 can no longer confirm the expired hold
        late_confirm = await client.post(
            f"/holds/{hold1_id}/confirm",
            headers={"Idempotency-Key": f"exp-late-{uuid4()}"},
            json={"user_id": "user-1"},
        )
        assert late_confirm.status_code in (404, 409)

        # 6. User 2 successfully holds and books that same seat
        hold2 = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"exp-hold2-{uuid4()}"},
            json={"user_id": "user-2", "seat_ids": [seat_id]},
        )
        assert hold2.status_code == 201, hold2.text
        hold2_id = hold2.json()["hold_id"]

        confirm2 = await client.post(
            f"/holds/{hold2_id}/confirm",
            headers={"Idempotency-Key": f"exp-confirm2-{uuid4()}"},
            json={"user_id": "user-2"},
        )
        assert confirm2.status_code == 200, confirm2.text
        assert confirm2.json()["status"] == "CONFIRMED"
        assert confirm2.json()["user_id"] == "user-2"


@pytest.mark.asyncio
async def test_active_cleanup_worker_reclaims_expired_seats() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=2)
        seat_id = seats[0]["id"]

        hold = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"exp-cleanup-{uuid4()}"},
            json={"user_id": "user-cleanup", "seat_ids": [seat_id], "ttl_seconds": 1},
        )
        assert hold.status_code == 201, hold.text

        await asyncio.sleep(1.5)

        async with async_session_factory() as session:
            await cleanup_expired_holds_batch(session, batch_size=500)
            row = (
                await session.execute(select(Seat).where(Seat.id == UUID(seat_id)))
            ).scalar_one()
            assert row.status == SeatStatus.AVAILABLE.value
            assert row.hold_id is None
            assert row.held_by is None
            assert row.held_until is None
