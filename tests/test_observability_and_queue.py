import os
from uuid import uuid4

import httpx
import pytest

BASE_URL = os.getenv("TEST_BASE_URL", "http://localhost:8000")


@pytest.mark.asyncio
async def test_metrics_and_request_id_middleware() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        custom_req_id = f"req-{uuid4()}"
        health = await client.get("/health", headers={"X-Request-ID": custom_req_id})
        assert health.status_code == 200
        assert health.headers.get("X-Request-ID") == custom_req_id

        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        body = metrics_resp.text
        for metric_name in (
            "holds_created_total",
            "holds_expired_total",
            "cache_hits_total",
            "cache_misses_total",
            "lock_acquisition_seconds",
        ):
            assert metric_name in body, f"Missing expected Prometheus metric: {metric_name}"


@pytest.mark.asyncio
async def test_virtual_waiting_room_fifo_and_admission_token() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        event_id = str(uuid4())

        j1 = await client.post(f"/events/{event_id}/queue/join", json={"user_id": "fan-1"})
        j2 = await client.post(f"/events/{event_id}/queue/join", json={"user_id": "fan-2"})
        assert j1.status_code == 200 and j1.json()["position"] == 1
        assert j2.status_code == 200 and j2.json()["position"] == 2

        # With admit_limit=1, fan-2 must wait while fan-1 is still ahead
        s2_wait = await client.get(
            f"/events/{event_id}/queue/status",
            params={"user_id": "fan-2", "admit_limit": 1},
        )
        assert s2_wait.status_code == 200
        assert s2_wait.json()["admitted"] is False
        assert s2_wait.json()["position"] == 2

        # fan-1 is admitted and receives a short-lived token
        s1_admit = await client.get(
            f"/events/{event_id}/queue/status",
            params={"user_id": "fan-1", "admit_limit": 1},
        )
        assert s1_admit.status_code == 200
        assert s1_admit.json()["admitted"] is True
        assert s1_admit.json()["admission_token"]

        # Now fan-2 moves to front and gets admitted
        s2_admit = await client.get(
            f"/events/{event_id}/queue/status",
            params={"user_id": "fan-2", "admit_limit": 1},
        )
        assert s2_admit.status_code == 200
        assert s2_admit.json()["admitted"] is True
        assert s2_admit.json()["admission_token"]
