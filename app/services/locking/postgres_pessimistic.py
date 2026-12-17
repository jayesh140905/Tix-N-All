from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.seat import Seat, SeatStatus
from app.services.locking.base import SeatLockStrategy


def is_seat_available(seat: Seat, now: datetime) -> bool:
    if seat.status == SeatStatus.AVAILABLE.value:
        return True
    if seat.status == SeatStatus.HELD.value and seat.held_until is not None and seat.held_until <= now:
        return True
    return False


class PostgresPessimisticStrategy(SeatLockStrategy):
    name = "postgres_pessimistic"

    async def acquire_hold(
        self,
        db: AsyncSession,
        event_id: UUID,
        user_id: str,
        sorted_seat_ids: list[UUID],
        ttl_seconds: int,
    ) -> tuple[UUID, list[UUID], datetime]:
        from app.services.hold_service import NotFoundError, SeatConflictError

        result = await db.execute(
            select(Seat)
            .where(Seat.event_id == event_id, Seat.id.in_(sorted_seat_ids))
            .order_by(Seat.id.asc())
            .with_for_update()
        )
        seats = list(result.scalars().all())

        if len(seats) != len(sorted_seat_ids):
            found_ids = {seat.id for seat in seats}
            missing = [str(sid) for sid in sorted_seat_ids if sid not in found_ids]
            raise NotFoundError(f"Seats not found for event {event_id}: {', '.join(missing)}")

        now = datetime.now(timezone.utc)
        unavailable = [seat.seat_number for seat in seats if not is_seat_available(seat, now)]
        if unavailable:
            raise SeatConflictError(f"Seats not available: {', '.join(unavailable)}")

        hold_id = uuid4()
        held_until = now + timedelta(seconds=ttl_seconds)

        for seat in seats:
            seat.status = SeatStatus.HELD.value
            seat.hold_id = hold_id
            seat.held_by = user_id
            seat.held_until = held_until
            seat.version += 1

        await db.flush()
        return hold_id, sorted_seat_ids, held_until
