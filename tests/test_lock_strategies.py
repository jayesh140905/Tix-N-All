import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.schemas.event import EventCreate
from app.services.event_service import create_event_with_seats, get_event_seats
from app.services.hold_service import SeatConflictError, create_hold, release_hold


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "strategy_name",
    ["postgres_pessimistic", "postgres_optimistic", "redis_lua"],
)
async def test_lock_strategy_zero_oversell(strategy_name: str) -> None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with session_factory() as setup_db:
            event = await create_event_with_seats(
                setup_db,
                EventCreate(
                    name=f"Strategy Test ({strategy_name})",
                    starts_at=datetime(2027, 10, 1, 19, 0, tzinfo=timezone.utc),
                    total_seats=2,
                ),
            )
            seats = await get_event_seats(setup_db, event.id)
            target_seat_id = seats[0].id

        async def attempt(i: int) -> str:
            async with session_factory() as db:
                try:
                    hold_id, _, _ = await create_hold(
                        db=db,
                        event_id=event.id,
                        user_id=f"user-{i}",
                        seat_ids=[target_seat_id],
                        strategy_name=strategy_name,
                    )
                    return str(hold_id)
                except SeatConflictError:
                    await db.rollback()
                    return "CONFLICT"

        results = await asyncio.gather(*(attempt(i) for i in range(40)))
        winners = [r for r in results if r != "CONFLICT"]
        conflicts = [r for r in results if r == "CONFLICT"]

        assert len(winners) == 1, f"{strategy_name}: expected 1 winner, got {len(winners)}"
        assert len(conflicts) == 39, f"{strategy_name}: expected 39 conflicts, got {len(conflicts)}"

        # Release and confirm another user can claim the seat immediately
        async with session_factory() as db:
            from uuid import UUID

            await release_hold(db, UUID(winners[0]), strategy_name=strategy_name)

        async with session_factory() as db:
            new_hold_id, _, _ = await create_hold(
                db=db,
                event_id=event.id,
                user_id="user-after-release",
                seat_ids=[target_seat_id],
                strategy_name=strategy_name,
            )
            assert new_hold_id is not None
    finally:
        await engine.dispose()
