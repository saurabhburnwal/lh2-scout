"""Read-only results and a narrowly scoped GitHub dispatch gateway."""

import os
import re
import secrets
import threading
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from uuid import UUID

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field

from .config import validate_web
from .db import connect
from .results import primary

ROOT = Path(__file__).parent


@asynccontextmanager
async def lifespan(app):
    validate_web()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
attempts = deque()
last_dispatch = float("-inf")
mutex = threading.Lock()


@app.middleware("http")
async def headers(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
        "form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(psycopg.Error)
async def db_error(request, exc):
    return JSONResponse({"detail": "Database unavailable. Retry shortly."}, status_code=503)


@app.get("/health")
def health():
    return {"status": "ok", "revision": os.getenv("SCOUT_REVISION", "local")}


@app.get("/")
def dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


def run_summary(row):
    # Preserve the GitHub event in the public API and expose dispatch provenance separately.
    if row and row["trigger"] == "external_cron":
        row = {**row, "trigger": "workflow_dispatch", "source": "cron-job.org"}
    if row and row["id"].isdigit():
        row = {
            **row,
            "url": f"https://github.com/{os.environ['SCOUT_REPOSITORY']}/actions/runs/{row['id']}",
        }
    return row


def project(row):
    return {
        **{
            k: row[k]
            for k in ("id", "company", "domain", "country", "status", "reason", "updated_at")
        },
        "primary": primary(row),
        "opportunity_count": len(row["opportunities"]),
    }


@app.get("/companies")
def companies():
    with connect(web=True) as db:
        rows = db.execute("SELECT * FROM assessments ORDER BY updated_at DESC").fetchall()
        runs = db.execute("""SELECT DISTINCT ON (trigger) * FROM runs
            WHERE trigger IN ('schedule','workflow_dispatch','external_cron') ORDER BY trigger, started_at DESC""").fetchall()
        scheduled = db.execute("""SELECT * FROM runs WHERE trigger='schedule' AND status='complete'
                                 ORDER BY started_at DESC LIMIT 1""").fetchone()
        history = db.execute("""SELECT * FROM runs WHERE trigger IN ('schedule','workflow_dispatch','external_cron')
                                ORDER BY started_at DESC LIMIT 40""").fetchall()
        return {
            "companies": [project(a) for a in rows],
            "runs": [run_summary(r) for r in runs],
            "history": [run_summary(r) for r in history],
            "last_schedule": run_summary(scheduled),
        }


@app.get("/companies/{company_id}")
def company(company_id: UUID):
    with connect(web=True) as db:
        row = db.execute("SELECT * FROM assessments WHERE id=%s", (company_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Assessment not found")
        key = row["research_key"]
        evidence = db.execute(
            """SELECT id,url,publisher,source_group,passage,method,
            fetched_at,content_hash,interaction FROM public_evidence
            WHERE research_key=%s ORDER BY id""",
            (key,),
        ).fetchall()
        model = db.execute(
            """SELECT owner,requests,state,model,dispatched_at,received_at
            FROM public_attempts WHERE research_key=%s""",
            (key,),
        ).fetchone()
        return {
            **project(row),
            "opportunities": row["opportunities"],
            "primary_index": row["primary_index"],
            "abstention": row["abstention"],
            "evidence": evidence,
            "model": model,
        }


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=150)


def authorize(review):
    now = monotonic()
    with mutex:
        while attempts and attempts[0] < now - 60:
            attempts.popleft()
        if len(attempts) >= 15:
            raise HTTPException(429, "Too many attempts. Wait one minute.")
        attempts.append(now)
    expected = os.getenv("REVIEWER_CODE", "")
    if not expected or not secrets.compare_digest(review.code.encode(), expected.encode()):
        raise HTTPException(403, "Enter a valid reviewer code.")


@app.post("/sheet")
def sheet(review: Review):
    authorize(review)
    if not os.getenv("SHEET_ID"):
        raise HTTPException(503, "No reviewer sheet configured.")
    return {"url": "https://docs.google.com/spreadsheets/d/" + os.environ["SHEET_ID"] + "/edit"}


def github(path, *, post=False):
    token = os.getenv("DISPATCH_TOKEN")
    repo = os.getenv("SCOUT_REPOSITORY", "")
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo):
        raise HTTPException(503, "Workflow access unavailable.")
    try:
        response = httpx.request(
            "POST" if post else "GET",
            f"https://api.github.com/repos/{repo}/actions/{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2026-03-10",
            },
            json={"ref": "main"} if post else None,
            timeout=12,
            follow_redirects=False,
        )
        if response.status_code == 404 and not post:
            raise HTTPException(404, "Run not found.")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise TypeError
        return data
    except (httpx.HTTPError, ValueError, TypeError):
        raise HTTPException(502, "GitHub could not confirm the workflow request.") from None


@app.post("/runs", status_code=202)
def dispatch(review: Review):
    global last_dispatch
    authorize(review)
    with mutex:
        if monotonic() - last_dispatch < 30:
            raise HTTPException(429, "A run was just requested. Wait 30 seconds.")
        last_dispatch = monotonic()
    data = github("workflows/pipeline.yml/dispatches", post=True)
    if not isinstance(data.get("workflow_run_id"), int):
        raise HTTPException(502, "GitHub did not return a run ID.")
    return {"id": str(data["workflow_run_id"]), "trigger": "workflow_dispatch", "status": "queued"}


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    if not re.fullmatch(r"[0-9]{1,20}|[0-9a-f-]{36}", run_id):
        raise HTTPException(404, "Run not found.")
    with connect(web=True) as db:
        result = db.execute("SELECT * FROM runs WHERE id=%s", (run_id,)).fetchone()
    if result and (result["status"] != "running" or not run_id.isdigit()):
        return run_summary(result)
    if not run_id.isdigit():
        raise HTTPException(404, "Run not found.")
    remote = github("runs/" + run_id)
    if remote.get("path") != ".github/workflows/pipeline.yml":
        raise HTTPException(404, "Not a Scout pipeline run.")
    event = {"trigger": remote.get("event")}
    if result:
        # The worker has already persisted the dispatch source.
        event = {"trigger": result["trigger"]}
    elif (
        remote.get("event") == "workflow_dispatch"
        and remote.get("display_title") == "Scout · cron-job.org"
    ):
        event["source"] = "cron-job.org"
    if remote.get("status") == "completed":
        return run_summary(
            {
                **(result or {}),
                "id": run_id,
                "status": "failed",
                "stage": "Workflow ended without a final worker update.",
                **event,
            }
        )
    return run_summary(result) or {
        "id": run_id,
        "status": "queued",
        **event,
        "stage": "Building worker" if remote.get("status") == "in_progress" else "Queued",
    }
