"""Read-only results and a narrowly scoped GitHub dispatch gateway."""

import hashlib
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
from .db import bounded_recovery, connect
from .judge import prose_review, with_scorecards
from .results import disposition, primary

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
    if row:
        label = row["status"].capitalize()
        if row["status"] == "complete" and row["failed"]:
            label = "Completed with issues"
        row = {**row, "display_status": label}
    if row and row["id"].isdigit():
        row = {
            **row,
            "url": f"https://github.com/{os.environ['SCOUT_REPOSITORY']}/actions/runs/{row['id']}",
        }
    return row


def membership(db):
    # A transaction-local scope works with pooled web connections.
    token = hashlib.sha256(os.environ["SHEET_ID"].encode()).hexdigest()
    db.execute("SELECT set_config('scout.workbook', %s, true)", (token,))


def project(row):
    scoped = "row_count" in row
    return {
        **{
            k: row[k]
            for k in ("id", "company", "domain", "country", "status", "reason", "updated_at")
        },
        **disposition(row),
        "scope": ("current" if row["row_count"] else "historical") if scoped else "unfiltered",
        "sheet_row_count": (row["row_count"] or 0) if scoped else None,
        "collection": row.get("collection", {}),
        "primary": primary(row),
        "opportunity_count": len(row["opportunities"]),
    }


@app.get("/companies")
def companies():
    with connect(web=True) as db, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        upgraded = bounded_recovery(db)
        if upgraded:
            membership(db)
            snapshot = db.execute("SELECT max(read_at) AS at FROM public_membership").fetchone()
            rows = db.execute("""SELECT a.*,s.row_count,m.state attempt_state,
                m.error_kind,m.retry_eligible,m.attempt_no FROM assessments a
                JOIN public_membership s USING(research_key) LEFT JOIN public_attempts m USING(research_key)
                ORDER BY a.updated_at DESC""").fetchall()
            scope = "current" if snapshot["at"] else "awaiting_snapshot"
        else:
            snapshot = {"at": None}
            scope = "unfiltered"
            rows = db.execute("""SELECT a.*,m.state attempt_state FROM assessments a
                LEFT JOIN public_attempts m USING(research_key) ORDER BY a.updated_at DESC""").fetchall()
        runs = db.execute("""SELECT DISTINCT ON (trigger) * FROM runs
            WHERE trigger IN ('schedule','workflow_dispatch','external_cron') ORDER BY trigger, started_at DESC""").fetchall()
        scheduled = db.execute("""SELECT * FROM runs WHERE trigger='schedule' AND status='complete'
                                 ORDER BY started_at DESC LIMIT 1""").fetchone()
        clean = db.execute("""SELECT * FROM runs r WHERE trigger='schedule' AND status='complete'
                AND failed=0 AND coalesce((to_jsonb(r)->>'deferred')::int,0)=0
                ORDER BY ended_at DESC LIMIT 1""").fetchone()
        completed = db.execute("""SELECT * FROM runs WHERE trigger IN ('schedule','workflow_dispatch','external_cron')
                AND status='complete' ORDER BY ended_at DESC LIMIT 1""").fetchone()
        history = db.execute("""SELECT * FROM runs WHERE trigger IN ('schedule','workflow_dispatch','external_cron')
                                ORDER BY started_at DESC LIMIT 40""").fetchall()
        return {
            "companies": [project(a) for a in rows],
            "scope": scope,
            "snapshot_at": snapshot["at"],
            "sheet_row_count": sum(a["row_count"] for a in rows) if upgraded else None,
            "last_clean_schedule": run_summary(clean),
            "last_completed": run_summary(completed),
            "schedule": "Every 15 minutes at :07, :22, :37 and :52 UTC",
            "runs": [run_summary(r) for r in runs],
            "history": [run_summary(r) for r in history],
            "last_schedule": run_summary(scheduled),
        }


@app.get("/companies/{company_id}")
def company(company_id: UUID):
    with connect(web=True) as db, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        upgraded = bounded_recovery(db)
        if upgraded:
            membership(db)
            query = """SELECT a.*,s.row_count,m.state attempt_state,
                m.error_kind,m.retry_eligible,m.attempt_no FROM assessments a
                LEFT JOIN public_membership s USING(research_key)
                LEFT JOIN public_attempts m USING(research_key) WHERE a.id=%s"""
        else:
            query = """SELECT a.*,m.state attempt_state FROM assessments a
                LEFT JOIN public_attempts m USING(research_key) WHERE a.id=%s"""
        row = db.execute(query, (company_id,)).fetchone()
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
            """SELECT owner,requests,state,model,dispatched_at,received_at,
            http_status,stage,elapsed_ms,retry_after,attempt_no,error_kind,retry_eligible,
            next_retry,successful_generations,validated_assessments
            FROM public_attempts WHERE research_key=%s"""
            if upgraded
            else """SELECT owner,requests,state,model,dispatched_at,received_at
               FROM public_attempts WHERE research_key=%s""",
            (key,),
        ).fetchone()
        if model and upgraded:
            model["attempts"] = db.execute(
                """SELECT owner,attempt_no,requests,state,model,dispatched_at,received_at,
                   http_status,retry_after,elapsed_ms,stage,generated,error_kind,retry_eligible,
                   next_retry FROM public_attempt_history WHERE research_key=%s ORDER BY attempt_no""",
                (key,),
            ).fetchall()
        return {
            **project(row),
            "opportunities": with_scorecards(row["opportunities"], evidence),
            "prose_review": prose_review(row["opportunities"], evidence),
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
