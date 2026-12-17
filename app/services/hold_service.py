from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.seat import Seat, SeatStatus

DEFAULT_HOLD_TTL_SECONDS = 300


class HoldServiceError(Exception):
    pass


class NotFoundError(HoldServiceError):
    pass


class SeatConflictError(HoldServiceError):
    pass


class HoldOwnershipError(HoldServiceError):
    pass


class HoldExpiredError(HoldServiceError):
    pass


def is_seat_available(seat: Seat, now: datetime) -> bool:
    if seat.status == SeatStatus.AVAILABLE.value:
        return True
    if seat.status == SeatStatus.HELD.value and seat.held_until is not None and seat.held_until <= now:
        return True
    return False


async def create_hold(
    db: AsyncSession,
    event_id: UUID,
    user_id: str,
    seat_ids: list[UUID],
    ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
    commit: bool = True,
) -> tuple[UUID, list[UUID], datetime]:
    # Deduplicate and sort ascending to enforce a global lock order and prevent deadlocks.
    sorted_seat_ids = sorted(set(seat_ids))

    event_exists = await db.execute(select(Event.id).where(Event.id == event_id))
    if event_exists.scalar_one_or_none() is None:
        raise NotFoundError(f"Event {event_id} not found")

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

    if commit:
        await db.commit()
    else:
        await db.flush()
    return hold_id, sorted_seat_ids, held_until


async def confirm_hold(
    db: AsyncSession,
    hold_id: UUID,
    user_id: str,
    commit: bool = True,
) -> Booking:
    result = await db.execute(
        select(Seat)
        .where(Seat.hold_id == hold_id)
        .order_by(Seat.id.asc())
        .with_for_update()
    )
    seats = list(result.scalars().all())

    if not seats:
        raise NotFoundError(f"Hold {hold_id} not found")

    now = datetime.now(timezone.utc)

    for seat in seats:
        if seat.status != SeatStatus.HELD.value:
            raise SeatConflictError(f"Seat {seat.seat_number} is not in HELD state")
        if seat.held_by != user_id:
            raise HoldOwnershipError("Hold belongs to a different user")
        if seat.held_until is None or seat.held_until <= now:
            raise HoldExpiredError(f"Hold {hold_id} has expired")

    event_id = seats[0].event_id
    for seat in seats:
        seat.status = SeatStatus.BOOKED.value
        seat.version += 1

    booking = Booking(
        id=uuid4(),
        event_id=event_id,
        user_id=user_id,
        hold_id=hold_id,
        status=BookingStatus.CONFIRMED.value,
    )
    db.add(booking)
    if commit:
        await db.commit()
        await db.refresh(booking)
    else:
        await db.flush()
        await db.refresh(booking)
    return booking


async def release_hold(
    db: AsyncSession,
    hold_id: UUID,
) -> tuple[UUID, list[UUID]]:
    result = await db.execute(
        select(Seat)
        .where(Seat.hold_id == hold_id)
        .order_by(Seat.id.asc())
        .with_for_update()
    )
    seats = list(result.scalars().all())

    if not seats:
        raise NotFoundError(f"Hold {hold_id} not found")

    for seat in seats:
        if seat.status != SeatStatus.HELD.value:
            raise SeatConflictError(f"Seat {seat.seat_number} cannot be released from {seat.status}")

    event_id = seats[0].event_id
    released_ids: list[UUID] = []
    for seat in seats:
        seat.status = SeatStatus.AVAILABLE.value
        seat.hold_id = None
        seat.held_by = None
        seat.held_until = None
        seat.version += 1
        released_ids.append(seat.id)

    await db.commit()
    return event_id, released_ids
