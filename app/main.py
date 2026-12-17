import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.events import router as events_router
from app.api.holds import router as holds_router
from app.api.waiting_room import router as waiting_room_router
from app.core.config import settings
from app.core.logging import configure_logging, request_id_ctx
from app.core.redis import close_redis
from app.services.expiry_worker import run_expiry_worker
from app.services.seat_cache_service import cache_stats

configure_logging()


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


@app.middleware("http")
async def request_id_middleware(request: Request, call_next) -> Response:
    req_id = request.headers.get("X-Request-ID") or str(uuid4())
    token = request_id_ctx.set(req_id)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response
    finally:
        request_id_ctx.reset(token)


app.include_router(events_router)
app.include_router(holds_router)
app.include_router(waiting_room_router)

Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "lock_strategy": settings.lock_strategy}


@app.get("/cache/stats", tags=["cache"])
async def get_cache_stats() -> dict[str, int]:
    return asdict(cache_stats)
