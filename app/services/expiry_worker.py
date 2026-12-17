import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.metrics import holds_expired_total
from app.models.seat import Seat, SeatStatus
from app.services.seat_cache_service import invalidate_events_seats_cache

logger = logging.getLogger("tixengine.expiry_worker")


async def cleanup_expired_holds_batch(
    db: AsyncSession,
    batch_size: int = settings.expiry_cleanup_batch_size,
) -> int:
    now = datetime.now(timezone.utc)

    expired_rows_result = await db.execute(
        select(Seat.id, Seat.event_id)
        .where(
            Seat.status == SeatStatus.HELD.value,
            Seat.held_until.is_not(None),
            Seat.held_until <= now,
        )
        .order_by(Seat.id.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    expired_rows = list(expired_rows_result.all())
    if not expired_rows:
        return 0

    expired_ids = [row[0] for row in expired_rows]
    affected_event_ids = {row[1] for row in expired_rows}

    await db.execute(
        update(Seat)
        .where(Seat.id.in_(expired_ids))
        .values(
            status=SeatStatus.AVAILABLE.value,
            hold_id=None,
            held_by=None,
            held_until=None,
            version=Seat.version + 1,
        )
    )
    await db.commit()
    holds_expired_total.inc(len(expired_ids))
    await invalidate_events_seats_cache(affected_event_ids)
    return len(expired_ids)


async def run_expiry_worker(
    stop_event: asyncio.Event,
    interval_seconds: int = settings.expiry_cleanup_interval_seconds,
    batch_size: int = settings.expiry_cleanup_batch_size,
) -> None:
    logger.info(
        "Expiry cleanup worker started (interval=%ss, batch_size=%s)",
        interval_seconds,
        batch_size,
    )
    total_reclaimed = 0

    while not stop_event.is_set():
        try:
            async with async_session_factory() as session:
                reclaimed = await cleanup_expired_holds_batch(session, batch_size=batch_size)
            if reclaimed > 0:
                total_reclaimed += reclaimed
                logger.info(
                    "Reclaimed %s expired held seat(s) (total=%s)",
                    reclaimed,
                    total_reclaimed,
                )
        except Exception:
            logger.exception("Error during expired holds cleanup sweep")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue

    logger.info("Expiry cleanup worker stopped cleanly (total_reclaimed=%s)", total_reclaimed)
