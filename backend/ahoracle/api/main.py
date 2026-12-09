from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .deps import init_db
from .analyst_routes import router as analyst_router
from .auth_routes import router as auth_router
from .ingest import router as ingest_router
from .routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # create any missing tables (no-op when they exist)
    yield


app = FastAPI(
    title="AHOracle API",
    description="Crowdsourced WoW Classic auction house data, per realm and faction.",
    version="0.2.0",
    lifespan=lifespan,
)

# Public, read-only data plus key-authenticated uploads (keys in a header, no cookies), so a
# wildcard origin without credentials is fine.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(router)
app.include_router(ingest_router)
app.include_router(analyst_router)
app.include_router(auth_router)


@app.get("/")
def read_root():
    return {
        "status": "ok",
        "message": "AHOracle API is running. Go to /docs for the Swagger UI.",
    }
