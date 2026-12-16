from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import Event
from app.models.seat import Seat, SeatStatus
from app.schemas.event import EventCreate


async def create_event_with_seats(db: AsyncSession, payload: EventCreate) -> Event:
    event = Event(
        id=uuid4(),
        name=payload.name,
        starts_at=payload.starts_at,
        total_seats=payload.total_seats,
    )
    db.add(event)
    await db.flush()

    pad_width = max(3, len(str(payload.total_seats)))
    seat_rows = [
        {
            "id": uuid4(),
            "event_id": event.id,
            "seat_number": f"S{i:0{pad_width}d}",
            "status": SeatStatus.AVAILABLE.value,
            "version": 1,
        }
        for i in range(1, payload.total_seats + 1)
    ]

    await db.execute(insert(Seat), seat_rows)
    await db.commit()
    await db.refresh(event)
    return event


async def get_event_by_id(db: AsyncSession, event_id: UUID) -> Event | None:
    result = await db.execute(select(Event).where(Event.id == event_id))
    return result.scalar_one_or_none()


async def get_event_seats(db: AsyncSession, event_id: UUID) -> list[Seat]:
    result = await db.execute(
        select(Seat).where(Seat.event_id == event_id).order_by(Seat.seat_number.asc())
    )
    return list(result.scalars().all())
