import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.health_probes.health import health_router
from api.v1.auth.api_routers import api_router as auth_router
from api.v1.chats.routes import router as chats_router
from api.v1.discover.routes import router as discover_router
from api.v1.profile.routes import router as profile_router
from api.v1.ws.routes import router as ws_router
from config.log.logger import logger
from service.v1.auth.util.register_user import initialize_auth_indexes
from service.v1.seed.demo_seed import seed_starter_community_if_enabled


def _parse_cors_origins() -> list[str]:
    raw = (os.getenv("CORS_ORIGINS") or "*").strip()
    if raw == "*":
        return ["*"]
    return [item.strip() for item in raw.split(",") if item.strip()]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("AfterPhive startup initiated.")
    await initialize_auth_indexes()
    await seed_starter_community_if_enabled()
    logger.info("AfterPhive startup tasks completed.")
    yield
    logger.info("AfterPhive shutdown initiated.")


app = FastAPI(
    title="AfterPhive API",
    description="100% Free Hobby, Sports & Evening Hangout Matcher — Swipe, 1-on-1 Chat & Group Squads",
    version="1.0.0",
    lifespan=lifespan,
)

cors_origins = _parse_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=(cors_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["Root"])
async def root():
    return {
        "app": "AfterPhive API",
        "status": "running",
        "docs": "/docs",
        "health": "/health",
    }


app.include_router(health_router)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(profile_router, prefix="/api/v1")
app.include_router(discover_router, prefix="/api/v1")
app.include_router(chats_router, prefix="/api/v1")
app.include_router(ws_router)
