import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from dataclasses import asdict

from fastapi import FastAPI

from app.api.events import router as events_router
from app.api.holds import router as holds_router
from app.core.config import settings
from app.core.redis import close_redis
from app.services.expiry_worker import run_expiry_worker
from app.services.seat_cache_service import cache_stats


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(
        run_expiry_worker(
            stop_event=stop_event,
            interval_seconds=settings.expiry_cleanup_interval_seconds,
            batch_size=settings.expiry_cleanup_batch_size,
        )
    )
    try:
        yield
    finally:
        stop_event.set()
        await worker_task
        await close_redis()


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(events_router)
app.include_router(holds_router)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/cache/stats", tags=["cache"])
async def get_cache_stats() -> dict[str, int]:
    return asdict(cache_stats)
