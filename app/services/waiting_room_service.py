import secrets
import time
from uuid import UUID

from app.core.redis import redis_client

DEFAULT_ADMIT_LIMIT = 50
DEFAULT_ADMISSION_TTL_SECONDS = 60


def _queue_key(event_id: UUID) -> str:
    return f"waiting_room:{event_id}"


def _admission_key(event_id: UUID, token: str) -> str:
    return f"admission:{event_id}:{token}"


async def join_waiting_room(event_id: UUID, user_id: str) -> int:
    qkey = _queue_key(event_id)
    now_score = time.time()
    # NX ensures re-joining preserves original FIFO timestamp
    await redis_client.zadd(qkey, {user_id: now_score}, nx=True)
    rank = await redis_client.zrank(qkey, user_id)
    return (rank + 1) if rank is not None else 1


async def poll_waiting_room(
    event_id: UUID,
    user_id: str,
    admit_limit: int = DEFAULT_ADMIT_LIMIT,
    token_ttl_seconds: int = DEFAULT_ADMISSION_TTL_SECONDS,
) -> dict[str, object]:
    qkey = _queue_key(event_id)
    rank = await redis_client.zrank(qkey, user_id)
    if rank is None:
        return {"admitted": False, "in_queue": False, "position": None, "admission_token": None}

    if rank < admit_limit:
        await redis_client.zrem(qkey, user_id)
        token = secrets.token_urlsafe(24)
        await redis_client.set(_admission_key(event_id, token), user_id, ex=token_ttl_seconds)
        return {
            "admitted": True,
            "in_queue": False,
            "position": 0,
            "admission_token": token,
            "expires_in_seconds": token_ttl_seconds,
        }

    return {
        "admitted": False,
        "in_queue": True,
        "position": rank + 1,
        "admission_token": None,
    }


async def verify_admission_token(event_id: UUID, user_id: str, token: str) -> bool:
    stored_user = await redis_client.get(_admission_key(event_id, token))
    return stored_user == user_id
