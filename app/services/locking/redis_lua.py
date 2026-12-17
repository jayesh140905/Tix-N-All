from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.seat import Seat, SeatStatus
from app.services.locking.base import SeatLockStrategy

# Atomic multi-seat claim: succeeds only if NONE of KEYS exist, then sets all with EX ttl.
_ACQUIRE_LUA = """
for i = 1, #KEYS do
    if redis.call('EXISTS', KEYS[i]) == 1 then
        return 0
    end
end
for i = 1, #KEYS do
    redis.call('SET', KEYS[i], ARGV[1], 'EX', tonumber(ARGV[2]))
end
return 1
"""


def _seat_lock_key(event_id: UUID, seat_id: UUID) -> str:
    return f"seat_lock:{event_id}:{seat_id}"


class RedisLuaStrategy(SeatLockStrategy):
    name = "redis_lua"

    async def acquire_hold(
        self,
        db: AsyncSession,
        event_id: UUID,
        user_id: str,
        sorted_seat_ids: list[UUID],
        ttl_seconds: int,
    ) -> tuple[UUID, list[UUID], datetime]:
        from app.services.hold_service import NotFoundError, SeatConflictError

        hold_id = uuid4()
        keys = [_seat_lock_key(event_id, sid) for sid in sorted_seat_ids]

        acquired = await redis_client.eval(_ACQUIRE_LUA, len(keys), *keys, str(hold_id), str(ttl_seconds))
        if not acquired:
            raise SeatConflictError("One or more requested seats are currently locked")

        try:
            existing_rows = (
                await db.execute(
                    select(Seat.id).where(
                        Seat.event_id == event_id,
                        Seat.id.in_(sorted_seat_ids),
                    )
                )
            ).scalars().all()

            if len(existing_rows) != len(sorted_seat_ids):
                found_ids = set(existing_rows)
                missing = [str(sid) for sid in sorted_seat_ids if sid not in found_ids]
                raise NotFoundError(f"Seats not found for event {event_id}: {', '.join(missing)}")

            now = datetime.now(timezone.utc)
            held_until = now + timedelta(seconds=ttl_seconds)

            upd = await db.execute(
                update(Seat)
                .where(
                    Seat.event_id == event_id,
                    Seat.id.in_(sorted_seat_ids),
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
            if upd.rowcount != len(sorted_seat_ids):
                raise SeatConflictError("One or more requested seats are not available")

            await db.flush()
            return hold_id, sorted_seat_ids, held_until
        except Exception:
            await redis_client.delete(*keys)
            raise

    async def on_release(self, event_id: UUID, seat_ids: list[UUID]) -> None:
        if not seat_ids:
            return
        keys = [_seat_lock_key(event_id, sid) for sid in seat_ids]
        await redis_client.delete(*keys)
