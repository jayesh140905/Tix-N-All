from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse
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
from app.services.idempotency_service import (
    acquire_idempotency_lock,
    compute_request_hash,
    get_idempotency_record,
    stage_idempotency_record,
)
from app.services.seat_cache_service import invalidate_event_seats_cache

router = APIRouter(tags=["holds"])


@router.post(
    "/events/{event_id}/holds",
    response_model=HoldResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_seat_hold(
    event_id: UUID,
    payload: HoldCreate,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=255),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    request_hash = compute_request_hash(
        {
            "endpoint": "create_hold",
            "event_id": str(event_id),
            "user_id": payload.user_id,
            "seat_ids": sorted(str(sid) for sid in set(payload.seat_ids)),
            "ttl_seconds": payload.ttl_seconds,
        }
    )

    await acquire_idempotency_lock(db, idempotency_key)
    existing = await get_idempotency_record(db, idempotency_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Idempotency-Key already used with a different request payload",
            )
        return JSONResponse(status_code=existing.status_code, content=existing.response_body)

    try:
        hold_id, seat_ids, held_until = await create_hold(
            db=db,
            event_id=event_id,
            user_id=payload.user_id,
            seat_ids=payload.seat_ids,
            ttl_seconds=payload.ttl_seconds,
            commit=False,
        )
    except NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SeatConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    response_model = HoldResponse(
        hold_id=hold_id,
        event_id=event_id,
        user_id=payload.user_id,
        seat_ids=seat_ids,
        held_until=held_until,
    )
    response_body = response_model.model_dump(mode="json")

    stage_idempotency_record(
        db,
        key=idempotency_key,
        user_id=payload.user_id,
        request_hash=request_hash,
        status_code=status.HTTP_201_CREATED,
        response_body=response_body,
    )
    await db.commit()
    await invalidate_event_seats_cache(event_id)
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=response_body)


@router.post(
    "/holds/{hold_id}/confirm",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
)
async def confirm_seat_hold(
    hold_id: UUID,
    payload: HoldConfirmRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=255),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    request_hash = compute_request_hash(
        {
            "endpoint": "confirm_hold",
            "hold_id": str(hold_id),
            "user_id": payload.user_id,
        }
    )

    await acquire_idempotency_lock(db, idempotency_key)
    existing = await get_idempotency_record(db, idempotency_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Idempotency-Key already used with a different request payload",
            )
        return JSONResponse(status_code=existing.status_code, content=existing.response_body)

    try:
        booking = await confirm_hold(
            db=db,
            hold_id=hold_id,
            user_id=payload.user_id,
            commit=False,
        )
    except NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except HoldOwnershipError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (SeatConflictError, HoldExpiredError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    response_body = BookingResponse.model_validate(booking).model_dump(mode="json")

    stage_idempotency_record(
        db,
        key=idempotency_key,
        user_id=payload.user_id,
        request_hash=request_hash,
        status_code=status.HTTP_200_OK,
        response_body=response_body,
    )
    await db.commit()
    await invalidate_event_seats_cache(booking.event_id)
    return JSONResponse(status_code=status.HTTP_200_OK, content=response_body)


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
        event_id, released_ids = await release_hold(db=db, hold_id=hold_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SeatConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    await invalidate_event_seats_cache(event_id)
    return HoldReleaseResponse(hold_id=hold_id, released_seat_ids=released_ids)
