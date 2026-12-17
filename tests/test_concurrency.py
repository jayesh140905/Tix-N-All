import asyncio
import os
from uuid import uuid4

import httpx
import pytest

BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8000")


async def _create_event(client: httpx.AsyncClient, total_seats: int = 10) -> tuple[str, list[dict]]:
    resp = await client.post(
        "/events",
        json={
            "name": "Concurrency Test Concert",
            "starts_at": "2027-06-01T19:00:00Z",
            "total_seats": total_seats,
        },
    )
    assert resp.status_code == 201, resp.text
    event_id = resp.json()["id"]

    seats_resp = await client.get(f"/events/{event_id}/seats")
    assert seats_resp.status_code == 200, seats_resp.text
    return event_id, seats_resp.json()["seats"]


@pytest.mark.asyncio
async def test_100_concurrent_holds_same_seat() -> None:
    limits = httpx.Limits(max_connections=120, max_keepalive_connections=120)
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0, limits=limits) as client:
        event_id, seats = await _create_event(client, total_seats=5)
        target_seat_id = seats[0]["id"]

        async def attempt_hold(i: int) -> httpx.Response:
            return await client.post(
                f"/events/{event_id}/holds",
                headers={"Idempotency-Key": f"concurrent-{uuid4()}"},
                json={"user_id": f"user-{i}", "seat_ids": [target_seat_id]},
            )

        responses = await asyncio.gather(*(attempt_hold(i) for i in range(100)))

        status_codes = [r.status_code for r in responses]
        created = [r for r in responses if r.status_code == 201]
        conflicts = [r for r in responses if r.status_code == 409]

        assert len(created) == 1, f"Expected 1 success, got {len(created)} (codes={set(status_codes)})"
        assert len(conflicts) == 99, f"Expected 99 conflicts, got {len(conflicts)}"

        winner = created[0].json()
        seats_after = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        target_after = next(s for s in seats_after if s["id"] == target_seat_id)
        assert target_after["status"] == "HELD"
        assert target_after["hold_id"] == winner["hold_id"]
        assert target_after["held_by"] == winner["user_id"]


@pytest.mark.asyncio
async def test_overlapping_seats_no_deadlock() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        event_id, seats = await _create_event(client, total_seats=20)

        for pair_idx in range(0, 20, 2):
            seat_a = seats[pair_idx]["id"]
            seat_b = seats[pair_idx + 1]["id"]

            r1, r2 = await asyncio.gather(
                client.post(
                    f"/events/{event_id}/holds",
                    headers={"Idempotency-Key": f"overlap-a-{uuid4()}"},
                    json={"user_id": "user-alpha", "seat_ids": [seat_a, seat_b]},
                ),
                client.post(
                    f"/events/{event_id}/holds",
                    headers={"Idempotency-Key": f"overlap-b-{uuid4()}"},
                    json={"user_id": "user-beta", "seat_ids": [seat_b, seat_a]},
                ),
            )

            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [201, 409], f"Expected [201, 409] without deadlock, got {codes}"


@pytest.mark.asyncio
async def test_hold_release_and_confirm_flow() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id, seats = await _create_event(client, total_seats=3)
        seat_ids = [seats[0]["id"], seats[1]["id"]]

        # 1. Hold seats
        hold_resp = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"flow-hold1-{uuid4()}"},
            json={"user_id": "alice", "seat_ids": seat_ids},
        )
        assert hold_resp.status_code == 201
        hold_id = hold_resp.json()["hold_id"]

        # 2. Release hold manually
        rel_resp = await client.delete(f"/holds/{hold_id}")
        assert rel_resp.status_code == 200
        assert set(rel_resp.json()["released_seat_ids"]) == set(seat_ids)

        # 3. Re-hold by another user
        hold2_resp = await client.post(
            f"/events/{event_id}/holds",
            headers={"Idempotency-Key": f"flow-hold2-{uuid4()}"},
            json={"user_id": "bob", "seat_ids": seat_ids},
        )
        assert hold2_resp.status_code == 201
        hold2_id = hold2_resp.json()["hold_id"]

        # 4. Wrong user cannot confirm
        wrong_confirm = await client.post(
            f"/holds/{hold2_id}/confirm",
            headers={"Idempotency-Key": f"flow-wrong-{uuid4()}"},
            json={"user_id": "alice"},
        )
        assert wrong_confirm.status_code == 403

        # 5. Owner confirms hold
        confirm_resp = await client.post(
            f"/holds/{hold2_id}/confirm",
            headers={"Idempotency-Key": f"flow-confirm-{uuid4()}"},
            json={"user_id": "bob"},
        )
        assert confirm_resp.status_code == 200
        booking = confirm_resp.json()
        assert booking["hold_id"] == hold2_id
        assert booking["user_id"] == "bob"
        assert booking["status"] == "CONFIRMED"

        # 6. Seats are now BOOKED
        seats_after = (await client.get(f"/events/{event_id}/seats")).json()["seats"]
        booked_ids = {s["id"] for s in seats_after if s["status"] == "BOOKED"}
        assert booked_ids == set(seat_ids)
