from fastapi import APIRouter

from config.db.mongo_db import USING_MONGODB

health_router = APIRouter(tags=["Health"])


@health_router.get("/health", summary="Render health probe")
async def health_check():
    return {
        "status": "healthy",
        "app": "AfterPhive API",
        "database": "mongodb" if USING_MONGODB else "in_memory",
        "message": "AfterPhive backend is live and ready for 5 PM!",
    }
