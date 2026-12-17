from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


class SeatLockStrategy(ABC):
    name: str

    @abstractmethod
    async def acquire_hold(
        self,
        db: AsyncSession,
        event_id: UUID,
        user_id: str,
        sorted_seat_ids: list[UUID],
        ttl_seconds: int,
    ) -> tuple[UUID, list[UUID], datetime]:
        """Claim all sorted_seat_ids atomically as HELD without committing the session."""

    async def on_release(self, event_id: UUID, seat_ids: list[UUID]) -> None:
        """Optional hook called after seats are manually released back to AVAILABLE."""
        return None
