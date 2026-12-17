from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.services.waiting_room_service import join_waiting_room, poll_waiting_room

router = APIRouter(prefix="/events/{event_id}/queue", tags=["waiting-room"])


class QueueJoinRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)


class QueueJoinResponse(BaseModel):
    event_id: UUID
    user_id: str
    position: int


@router.post("/join", response_model=QueueJoinResponse)
async def join_queue(event_id: UUID, payload: QueueJoinRequest) -> QueueJoinResponse:
    position = await join_waiting_room(event_id, payload.user_id)
    return QueueJoinResponse(event_id=event_id, user_id=payload.user_id, position=position)


@router.get("/status")
async def queue_status(
    event_id: UUID,
    user_id: str = Query(..., min_length=1, max_length=128),
    admit_limit: int = Query(default=50, ge=1, le=1000),
) -> dict[str, object]:
    return await poll_waiting_room(event_id, user_id, admit_limit=admit_limit)
