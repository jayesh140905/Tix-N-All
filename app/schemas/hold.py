from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class HoldCreate(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)
    seat_ids: list[UUID] = Field(..., min_length=1)


class HoldResponse(BaseModel):
    hold_id: UUID
    event_id: UUID
    user_id: str
    seat_ids: list[UUID]
    held_until: datetime


class HoldConfirmRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)


class BookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_id: UUID
    user_id: str
    hold_id: UUID
    status: str
    created_at: datetime


class HoldReleaseResponse(BaseModel):
    hold_id: UUID
    released_seat_ids: list[UUID]
