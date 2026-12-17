from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.event import EventCreate, EventResponse, EventSeatsResponse
from app.services.event_service import create_event_with_seats
from app.services.seat_cache_service import get_event_seats_cached

router = APIRouter(prefix="/events", tags=["events"])


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
async def create_event(
    payload: EventCreate,
    db: AsyncSession = Depends(get_db),
) -> EventResponse:
    event = await create_event_with_seats(db, payload)
    return EventResponse.model_validate(event)


@router.get("/{event_id}/seats", response_model=EventSeatsResponse)
async def list_event_seats(
    event_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> EventSeatsResponse:
    payload = await get_event_seats_cached(db, event_id)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Event {event_id} not found",
        )
    return EventSeatsResponse.model_validate(payload)
