from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EventCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    starts_at: datetime
    total_seats: int = Field(..., ge=1, le=100_000)


class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    starts_at: datetime
    total_seats: int


class SeatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_id: UUID
    seat_number: str
    status: str
    hold_id: UUID | None = None
    held_by: str | None = None
    held_until: datetime | None = None
    version: int


class EventSeatsResponse(BaseModel):
    event_id: UUID
    total_seats: int
    seats: list[SeatResponse]
