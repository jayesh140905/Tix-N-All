from fastapi import FastAPI

from app.api.events import router as events_router
from app.api.holds import router as holds_router
from app.core.config import settings

app = FastAPI(title=settings.app_name)
app.include_router(events_router)
app.include_router(holds_router)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}
