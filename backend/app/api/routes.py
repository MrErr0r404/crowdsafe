"""The whole HTTP API."""
from fastapi import APIRouter

from app.api import auth, comparisons, replay, runs, scenarios, venues, videos

router = APIRouter(prefix="/api/v1")
for part in (auth, venues, scenarios, runs, replay, comparisons, videos):
    router.include_router(part.router)
