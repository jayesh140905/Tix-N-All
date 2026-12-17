from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.seat import Seat, SeatStatus
from app.services.locking.base import SeatLockStrategy
from app.services.locking.postgres_pessimistic import is_seat_available


class PostgresOptimisticStrategy(SeatLockStrategy):
    name = "postgres_optimistic"

    async def acquire_hold(
        self,
        db: AsyncSession,
        event_id: UUID,
        user_id: str,
        sorted_seat_ids: list[UUID],
        ttl_seconds: int,
    ) -> tuple[UUID, list[UUID], datetime]:
        from app.services.hold_service import NotFoundError, SeatConflictError

        # Lock-free read of current seat states and versions
        result = await db.execute(
            select(Seat)
            .where(Seat.event_id == event_id, Seat.id.in_(sorted_seat_ids))
            .order_by(Seat.id.asc())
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

        # Optimistic compare-and-swap (CAS) update per seat using version
        for seat in seats:
            upd = await db.execute(
                update(Seat)
                .where(
                    Seat.id == seat.id,
                    Seat.event_id == event_id,
                    Seat.version == seat.version,
                    or_(
                        Seat.status == SeatStatus.AVAILABLE.value,
                        and_(
                            Seat.status == SeatStatus.HELD.value,
                            Seat.held_until.is_not(None),
                            Seat.held_until <= now,
                        ),
                    ),
                )
                .values(
                    status=SeatStatus.HELD.value,
                    hold_id=hold_id,
                    held_by=user_id,
                    held_until=held_until,
                    version=Seat.version + 1,
                )
            )
            if upd.rowcount != 1:
                raise SeatConflictError(
                    f"Optimistic lock conflict on seat {seat.seat_number}; please retry"
                )

        await db.flush()
        return hold_id, sorted_seat_ids, held_until
