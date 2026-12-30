import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Deque, Dict

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from api.health_probes.health import health_router
from api.v1.auth.api_routers import api_router as auth_router
from api.v1.chats.routes import router as chats_router
from api.v1.discover.routes import router as discover_router
from api.v1.profile.routes import router as profile_router
from api.v1.ws.routes import router as ws_router
from config.log.logger import logger
from service.v1.auth.util.register_user import initialize_auth_indexes
from service.v1.chat import chat_service
from service.v1.realtime.ws_manager import ws_manager
from service.v1.seed.demo_seed import seed_starter_community_if_enabled

IS_PRODUCTION = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"
RATE_LIMIT_MAX_REQ_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MINUTE") or "240")
_IP_REQUEST_WINDOWS: Dict[str, Deque[float]] = defaultdict(deque)


def _parse_cors_origins() -> list[str]:
    raw = (os.getenv("CORS_ORIGINS") or "").strip()
    if raw == "*":
        return ["*"]
    if raw:
        return [item.strip() for item in raw.split(",") if item.strip()]
    if IS_PRODUCTION:
        return [
            "https://afterphive.app",
            "https://www.afterphive.app",
            "https://afterphive-backend.onrender.com",
            "https://awalk-145dc.web.app",
            "https://awalk-145dc.firebaseapp.com",
        ]
    return ["*"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("AfterPhive v2.0 startup initiated.")
    await ws_manager.startup()
    await initialize_auth_indexes()
    await seed_starter_community_if_enabled()
    logger.info("AfterPhive v2.0 startup tasks completed.")
    yield
    await ws_manager.shutdown()
    logger.info("AfterPhive v2.0 shutdown initiated.")


app = FastAPI(
    title="AfterPhive API",
    description="100% Free Hobby, Sports & Evening Hangout Matcher — Swipe, 1-on-1 Chat & Group Squads",
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

cors_origins = _parse_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=(cors_origins != ["*"]),
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Timezone-Offset-Minutes"],
)


def _extract_client_ip(request: Request) -> str:
    peer = (request.client.host if request.client else "unknown") or "unknown"
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        # Reverse proxies (Render/Cloudflare) append the true client IP on the right;
        # never trust attacker-controlled leftmost X-Forwarded-For entries.
        rightmost = xff.rsplit(",", 1)[-1].strip()
        if rightmost:
            return rightmost
    return peer


@app.middleware("http")
async def security_headers_and_rate_limit_middleware(request: Request, call_next):
    raw_peer = (request.client.host if request.client else "") or ""
    has_xff = bool((request.headers.get("x-forwarded-for") or "").strip())
    is_direct_test_loopback = (
        not has_xff and raw_peer in ("testclient", "127.0.0.1", "localhost", "::1")
    )
    client_host = _extract_client_ip(request)
    if not is_direct_test_loopback and RATE_LIMIT_MAX_REQ_PER_MIN > 0:
        now = time.monotonic()
        bucket = _IP_REQUEST_WINDOWS[client_host]
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_MAX_REQ_PER_MIN:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please slow down and try again shortly."},
                headers={"Retry-After": "15"},
            )
        bucket.append(now)
        if len(_IP_REQUEST_WINDOWS) > 10000:
            stale_ips = [ip for ip, q in _IP_REQUEST_WINDOWS.items() if not q or now - q[-1] > 60.0]
            for ip in stale_ips[:5000]:
                _IP_REQUEST_WINDOWS.pop(ip, None)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if request.url.path not in ("/docs", "/redoc"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data: https:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
    if IS_PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/", tags=["Root"])
async def root():
    payload = {
        "app": "AfterPhive API",
        "version": "2.0.0",
        "status": "running",
        "health": "/health",
    }
    if not IS_PRODUCTION:
        payload["docs"] = "/docs"
    return payload


@app.get("/plan/{short_code}", response_class=HTMLResponse, include_in_schema=not IS_PRODUCTION)
async def shareable_game_pass_page(short_code: str, request: Request):
    """Viral 'Fill the Court' Game Pass Card with OpenGraph preview & deep link."""
    base_override = str(request.base_url).rstrip("/") if not os.getenv("PUBLIC_SHARE_BASE_URL") else None
    pass_data = await chat_service.get_plan_by_short_code(short_code, base_url_override=base_override)
    return HTMLResponse(content=chat_service.render_game_pass_html(pass_data))


app.include_router(health_router)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(profile_router, prefix="/api/v1")
app.include_router(discover_router, prefix="/api/v1")
app.include_router(chats_router, prefix="/api/v1")
app.include_router(ws_router)
