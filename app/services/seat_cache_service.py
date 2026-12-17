import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.metrics import cache_hits_total, cache_misses_total
from app.core.redis import redis_client
from app.models.seat import SeatStatus
from app.schemas.event import EventSeatsResponse, SeatResponse
from app.services.event_service import get_event_by_id, get_event_seats


@dataclass
class CacheStats:
    cache_hits: int = 0
    cache_misses: int = 0
    db_seat_reads: int = 0
    coalesced_requests: int = 0
    invalidations: int = 0


cache_stats = CacheStats()

_inflight: dict[UUID, asyncio.Future[dict[str, Any] | None]] = {}


def _cache_key(event_id: UUID) -> str:
    return f"event:{event_id}:seats"


def _normalize_expired_in_payload(payload: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    seats = payload.get("seats", [])
    for seat in seats:
        if seat.get("status") == SeatStatus.HELD.value and seat.get("held_until"):
            held_until = datetime.fromisoformat(seat["held_until"])
            if held_until <= now:
                seat["status"] = SeatStatus.AVAILABLE.value
                seat["hold_id"] = None
                seat["held_by"] = None
                seat["held_until"] = None
    return payload


async def _load_event_seats_from_db(db: AsyncSession, event_id: UUID) -> dict[str, Any] | None:
    cache_stats.db_seat_reads += 1
    event = await get_event_by_id(db, event_id)
    if event is None:
        return None

    seats = await get_event_seats(db, event_id)
    now = datetime.now(timezone.utc)
    normalized_seats: list[SeatResponse] = []
    for seat in seats:
        if seat.status == SeatStatus.HELD.value and seat.held_until is not None and seat.held_until <= now:
            normalized_seats.append(
                SeatResponse(
                    id=seat.id,
                    event_id=seat.event_id,
                    seat_number=seat.seat_number,
                    status=SeatStatus.AVAILABLE.value,
                    hold_id=None,
                    held_by=None,
                    held_until=None,
                    version=seat.version,
                )
            )
        else:
            normalized_seats.append(SeatResponse.model_validate(seat))

    response = EventSeatsResponse(
        event_id=event.id,
        total_seats=event.total_seats,
        seats=normalized_seats,
    )
    return response.model_dump(mode="json")


async def get_event_seats_cached(db: AsyncSession, event_id: UUID) -> dict[str, Any] | None:
    key = _cache_key(event_id)

    cached_raw = await redis_client.get(key)
    if cached_raw is not None:
        cache_stats.cache_hits += 1
        cache_hits_total.inc()
        return _normalize_expired_in_payload(json.loads(cached_raw))

    cache_stats.cache_misses += 1
    cache_misses_total.inc()

    # In-process request coalescing (singleflight):
    # Only one coroutine queries Postgres on a cache miss; concurrent callers await its Future.
    existing_future = _inflight.get(event_id)
    if existing_future is not None:
        cache_stats.coalesced_requests += 1
        result = await asyncio.shield(existing_future)
        return _normalize_expired_in_payload(result) if result is not None else None

    loop = asyncio.get_running_loop()
    future: asyncio.Future[dict[str, Any] | None] = loop.create_future()
    _inflight[event_id] = future

    try:
        # Double-check Redis in case another caller populated it right before we registered.
        cached_raw = await redis_client.get(key)
        if cached_raw is not None:
            payload = json.loads(cached_raw)
        else:
            payload = await _load_event_seats_from_db(db, event_id)
            if payload is not None:
                await redis_client.set(key, json.dumps(payload), ex=settings.seat_cache_ttl_seconds)

        if not future.done():
            future.set_result(payload)
        return _normalize_expired_in_payload(payload) if payload is not None else None
    except Exception as exc:
        if not future.done():
            future.set_exception(exc)
        raise
    finally:
        _inflight.pop(event_id, None)


async def invalidate_event_seats_cache(event_id: UUID) -> None:
    cache_stats.invalidations += 1
    await redis_client.delete(_cache_key(event_id))


async def invalidate_events_seats_cache(event_ids: set[UUID]) -> None:
    if not event_ids:
        return
    cache_stats.invalidations += len(event_ids)
    await redis_client.delete(*(_cache_key(eid) for eid in event_ids))
