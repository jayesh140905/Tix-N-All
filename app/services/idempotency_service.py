import hashlib
import json
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.idempotency import IdempotencyKey


class IdempotencyConflictError(Exception):
    pass


def compute_request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def acquire_idempotency_lock(db: AsyncSession, key: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})


async def get_idempotency_record(db: AsyncSession, key: str) -> IdempotencyKey | None:
    result = await db.execute(select(IdempotencyKey).where(IdempotencyKey.key == key))
    return result.scalar_one_or_none()


def stage_idempotency_record(
    db: AsyncSession,
    *,
    key: str,
    user_id: str,
    request_hash: str,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    db.add(
        IdempotencyKey(
            key=key,
            user_id=user_id,
            request_hash=request_hash,
            status_code=status_code,
            response_body=response_body,
        )
    )
