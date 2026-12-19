import os
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI
from helpers.tenants.context import bind_tenant
from helpers.tests.history_helper import HISTORY_CONFLICT
from helpers.course_versions import visibility_helper
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
import uvicorn
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from core.database import engine
from core.config import settings
from core.init_db import init_database
from routers import routes
from helpers.uploads.middleware_helper import TusMiddleware

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.ENV == "development" or settings.ENV == "production":
        # async with engine.begin() as conn:
        #     await conn.run_sync(Base.metadata.create_all)
        print("")

    try:
        await init_database()
    except Exception as e:
        print(f"Failed to initialize database: {e}")
        if settings.ENV == "production":
            raise

    print("Application started successfully")

    yield

    await engine.dispose()


app = FastAPI(
    title="Education Reviews Platform",
    version="1.0.0",
    lifespan=lifespan,
    debug=settings.DEBUG,
)

app.add_middleware(TusMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition", "Location",
        "Tus-Resumable", "Tus-Version", "Tus-Extension", "Tus-Max-Size", "Tus-Checksum-Algorithm",
        "Upload-Offset", "Upload-Length", "Upload-Metadata", "Upload-Expires",
    ],
)


for router in routes:
    app.include_router(router, prefix="/api", dependencies=[Depends(bind_tenant)])

os.makedirs(settings.UPLOAD_DIR, exist_ok=True)

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.APP_RELOAD,
        log_level=settings.APP_LOG_LEVEL.lower(),
    )


@app.exception_handler(IntegrityError)
async def release_integrity_error(request, error):
    original = error.orig
    diagnostic = getattr(original, "diag", None)
    name = getattr(diagnostic, "constraint_name", None)
    if name is None:
        name = getattr(getattr(original, "__cause__", None), "constraint_name", None)
    if name in ("test_attempts_test_id_fkey", "question_attempts_question_id_fkey") and request.method == "DELETE":
        return JSONResponse(status_code=409, content={"detail": HISTORY_CONFLICT})
    if name in ("course_draft_required", "course_version_immutable"):
        return JSONResponse(status_code=409, content={"detail": "Edit the course draft and request publication"})
    raise error
