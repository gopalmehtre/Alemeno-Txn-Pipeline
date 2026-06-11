from fastapi import FastAPI
from contextlib import asynccontextmanager
from app.db.session import init_db
from app.api.routes.jobs import router as jobs_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(
    title="AI-Powered Transaction Processing Pipeline",
    description="Backend + DevOps internship assignment — Alemeno",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(jobs_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
