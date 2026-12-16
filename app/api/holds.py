from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.hold import (
    BookingResponse,
    HoldConfirmRequest,
    HoldCreate,
    HoldReleaseResponse,
    HoldResponse,
)
from app.services.hold_service import (
    HoldExpiredError,
    HoldOwnershipError,
    NotFoundError,
    SeatConflictError,
    confirm_hold,
    create_hold,
    release_hold,
)

router = APIRouter(tags=["holds"])


@router.post(
    "/events/{event_id}/holds",
    response_model=HoldResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_seat_hold(
    event_id: UUID,
    payload: HoldCreate,
    db: AsyncSession = Depends(get_db),
) -> HoldResponse:
    try:
        hold_id, seat_ids, held_until = await create_hold(
            db=db,
            event_id=event_id,
            user_id=payload.user_id,
            seat_ids=payload.seat_ids,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SeatConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return HoldResponse(
        hold_id=hold_id,
        event_id=event_id,
        user_id=payload.user_id,
        seat_ids=seat_ids,
        held_until=held_until,
    )


@router.post(
    "/holds/{hold_id}/confirm",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
)
async def confirm_seat_hold(
    hold_id: UUID,
    payload: HoldConfirmRequest,
    db: AsyncSession = Depends(get_db),
) -> BookingResponse:
    try:
        booking = await confirm_hold(db=db, hold_id=hold_id, user_id=payload.user_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except HoldOwnershipError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (SeatConflictError, HoldExpiredError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return BookingResponse.model_validate(booking)


@router.delete(
    "/holds/{hold_id}",
    response_model=HoldReleaseResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_seat_hold(
    hold_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> HoldReleaseResponse:
    try:
        released_ids = await release_hold(db=db, hold_id=hold_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SeatConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return HoldReleaseResponse(hold_id=hold_id, released_seat_ids=released_ids)
