import os
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .database import initialize
from .investigator import benchmark, investigate
from .tools import MetadataTools


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield


app = FastAPI(
    title="Traceback AI",
    description="Evidence-first data incident investigation",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(sqlite3.Error)
async def metadata_store_error(_: Request, __: sqlite3.Error) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Required metadata is temporarily unavailable; no root cause was produced."},
    )


class InvestigationRequest(BaseModel):
    mode: str = "auto"


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/incidents")
def list_incidents() -> list[dict]:
    return MetadataTools().list_incidents()


@app.get("/api/incidents/{incident_id}")
def incident_detail(incident_id: str) -> dict:
    tools = MetadataTools()
    incident = tools.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    failed = tools.get_evidence(incident["initial_evidence_id"])
    return {
        "id": incident["id"],
        "title": incident["title"],
        "failed_asset_id": incident["failed_asset_id"],
        "failed_asset_name": incident["failed_asset_name"],
        "detected_at": incident["detected_at"],
        "symptom": incident["symptom"],
        "failed_test": failed["details"].get("test") if failed else None,
        "failed_column": failed["details"].get("column") if failed else None,
    }


@app.post("/api/incidents/{incident_id}/investigate")
def run_investigation(incident_id: str, request: InvestigationRequest) -> dict:
    try:
        return investigate(incident_id, request.mode)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/benchmark")
def benchmark_results() -> dict:
    return benchmark()
