"""FastAPI app. Every route lives under /api so the frontend host can forward /api/* here.

Routes that make LLM calls: POST /api/runs, POST /api/runs/{id}/approve, POST /api/runs/{id}/rerun
(and, in the background after each run, 2 jury calls). Feedback makes 1 embedding call. Everything else makes none.
"""
import io
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres.aio import AsyncPostgresStore
from PIL import Image
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from . import memory as M
from .auth import (admin_user, clear_session, current_user, member_user, new_guest, optional_user, set_session,
                   verify_google)
from .config import get_settings
from .evals import summary
from .graph import ExecutorName, build_graph, load_tool_specs, serializer
from .llm import embeddings
from .runs import RunManager, public_result
from .tools import build_ics

log = logging.getLogger("gusteau")
ALLOWED_IMAGES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    # prepare_threshold=0 keeps Neon's connection pooler happy; check() drops connections Neon closed while idle
    async with AsyncConnectionPool(s.database_url.get_secret_value(), max_size=5, open=False,
                                   kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
                                   check=AsyncConnectionPool.check_connection) as pool:
        store = AsyncPostgresStore(pool, index={"dims": s.embed_dims, "embed": embeddings(), "fields": ["text"]})
        checkpointer = AsyncPostgresSaver(pool, serde=serializer())
        await store.setup()
        await checkpointer.setup()
        await setup_app(app, store, checkpointer)
        yield


async def setup_app(app: FastAPI, store, checkpointer):
    await load_tool_specs()
    app.state.store = store
    app.state.checkpointer = checkpointer
    app.state.runs = RunManager(build_graph().compile(store=store, checkpointer=checkpointer), store)


app = FastAPI(title="Gusteau Plan API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security(request: Request, call_next):
    # CSRF guard: state-changing requests must come from our own frontend
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = (request.headers.get("origin") or "").rstrip("/")
        if origin not in get_settings().origins:
            return JSONResponse({"detail": "Request blocked."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)  # details stay in server logs
    return JSONResponse({"detail": "Something went wrong."}, status_code=500)


def store(request: Request):
    return request.app.state.store


def runs(request: Request) -> RunManager:
    return request.app.state.runs


# ---------- health & auth ----------

@app.get("/api/health")
async def health():
    return {"ok": True}


class GoogleLogin(BaseModel):
    credential: str = Field(max_length=4096)


@app.post("/api/auth/google")
async def login(body: GoogleLogin, request: Request, response: Response, st=Depends(store),
                rm: RunManager = Depends(runs)):
    user = await verify_google(body.credential)
    before = optional_user(request)
    if before and before.get("guest"):  # trial runs move into the account
        rm.transfer(before["uid"], user["uid"])
        await M.move_guest_runs(st, before["uid"], user["uid"])
    set_session(response, user)
    return {"name": user["name"]}


@app.post("/api/auth/guest")
async def start_trial(request: Request, response: Response):
    """No LLM calls. Starts a guest session for the free runs; an existing session is kept as it is."""
    if not optional_user(request):
        set_session(response, new_guest())
    return {"ok": True}


@app.get("/api/trial")
async def trial(request: Request, st=Depends(store)):
    """Free runs this browser has left. Public: the planner shows it before anyone signs in."""
    user, total = optional_user(request), get_settings().guest_runs
    if user and not user.get("guest"):
        return {"trials_left": 0}
    used = await M.trials_used(st, user["uid"]) if user else 0
    return {"trials_left": max(total - used, 0)}


@app.post("/api/auth/logout")
async def logout(response: Response):
    clear_session(response)
    return {"ok": True}


@app.get("/api/me")
async def me(user=Depends(current_user)):
    return {"id": user["uid"], "name": user["name"], "guest": bool(user.get("guest")),
            "is_admin": user["uid"] == get_settings().admin_google_id}


# ---------- runs ----------

@app.post("/api/runs")
async def start_run(goal: str = Form(min_length=1, max_length=1000), mood: str = Form("", max_length=100),
                    image: UploadFile | None = File(None), user=Depends(current_user),
                    st=Depends(store), rm: RunManager = Depends(runs)):
    s = get_settings()
    if rm.has_active(user["uid"]):
        raise HTTPException(409, "You already have a run in progress.")
    photo = None
    if image is not None:
        data = await image.read(s.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > s.max_upload_mb * 1024 * 1024:
            raise HTTPException(413, f"Photos must be under {s.max_upload_mb} MB.")
        try:
            fmt = Image.open(io.BytesIO(data)).format  # check the real file type, not the file name
        except Exception:
            fmt = None
        if fmt not in ALLOWED_IMAGES:
            raise HTTPException(415, "Photos must be JPG, PNG or WEBP.")
        photo = (data, ALLOWED_IMAGES[fmt])
    await _count(st, user)
    return {"run_id": await rm.start(user, goal, mood.strip(), photo)}


async def _count(st, user: dict):
    """Every run and rerun uses LLM calls, so both count against the caps."""
    s = get_settings()
    try:
        if user.get("guest"):
            await M.count_trial(st, user["uid"], s.guest_runs, s.guest_runs_per_day, s.runs_per_day)
        else:
            await M.count_run(st, user["uid"], s.runs_per_user_per_day, s.runs_per_day)
    except M.CapReached as e:
        raise HTTPException(429, str(e))


async def _owned_run(run_id: str, user: dict, st) -> dict:
    run = await M.get_run(st, user["uid"], run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    return run


@app.get("/api/runs")
async def list_runs(user=Depends(current_user), st=Depends(store)):
    return await M.list_runs(st, user["uid"])


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str, request: Request, user=Depends(current_user), st=Depends(store)):
    run = await _owned_run(run_id, user, st)
    snap = await request.app.state.runs.graph.aget_state(RunManager._config(run_id))
    return {"run_id": run_id, **run, **(public_result(snap.values) if snap.values else {})}


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str, user=Depends(current_user), rm: RunManager = Depends(runs)):
    h = rm.get(run_id, user["uid"])
    if not h:
        raise HTTPException(404, "This run isn't live. Load it from your run history instead.")
    return StreamingResponse(rm.events(h), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class EditedTask(BaseModel):
    executor: ExecutorName
    description: str = Field(min_length=1, max_length=300)


class Approval(BaseModel):
    tasks: list[EditedTask] = Field(default_factory=list, max_length=6)
    keywords: dict[str, str] = Field(default_factory=dict, max_length=10)  # allergy -> "a, b, c"


@app.post("/api/runs/{run_id}/approve")
async def approve(run_id: str, body: Approval, user=Depends(current_user), rm: RunManager = Depends(runs)):
    h = rm.get(run_id, user["uid"])
    if not h or h.status != "review":
        raise HTTPException(409, "This run isn't waiting for approval.")
    keywords = {a.strip().lower()[:60]: [k.strip().lower()[:40] for k in line.split(",") if k.strip()][:20]
                for a, line in body.keywords.items()}
    await rm.approve(h, {"tasks": [t.model_dump() for t in body.tasks], "keywords": keywords})
    return {"ok": True}


class StepEdit(BaseModel):
    task_id: int = Field(ge=1, le=6)
    description: str = Field(min_length=1, max_length=300)


@app.patch("/api/runs/{run_id}/plan")
async def edit_future_step(run_id: str, body: StepEdit, user=Depends(current_user), rm: RunManager = Depends(runs)):
    h = rm.get(run_id, user["uid"])
    if not h or h.status != "running":
        raise HTTPException(409, "This run isn't running.")
    if not rm.edit(h, body.task_id, body.description):
        raise HTTPException(409, "That step has already started. Edit it after the run and rerun from there.")
    return {"ok": True}


@app.post("/api/runs/{run_id}/stop")
async def stop(run_id: str, user=Depends(current_user), rm: RunManager = Depends(runs)):
    h = rm.get(run_id, user["uid"])
    if not h or h.status not in ("planning", "running", "review"):
        raise HTTPException(409, "This run isn't active.")
    if h.status == "review":
        await rm._finish(h, "stopped", "The run was stopped before it started.")
    else:
        await rm.stop(h)
    return {"ok": True}


@app.post("/api/runs/{run_id}/rerun")
async def rerun(run_id: str, body: StepEdit, user=Depends(current_user), st=Depends(store),
                rm: RunManager = Depends(runs)):
    run = await _owned_run(run_id, user, st)
    if run["status"] not in ("done", "stopped", "error") or rm.has_active(user["uid"]):
        raise HTTPException(409, "Wait for your current run to finish first.")
    values = (await rm.graph.aget_state(RunManager._config(run_id))).values
    if not values or not any(t.id == body.task_id for t in values["plan"].tasks):
        raise HTTPException(404, "Step not found.")
    await _count(st, user)
    await rm.rerun(user, run_id, body.task_id, body.description)
    return {"ok": True}


@app.get("/api/runs/{run_id}/calendar.ics")
async def calendar_file(run_id: str, request: Request, user=Depends(current_user), st=Depends(store)):
    await _owned_run(run_id, user, st)
    values = (await request.app.state.runs.graph.aget_state(RunManager._config(run_id))).values
    events = (values or {}).get("calendar_events") or []
    if not events:
        raise HTTPException(404, "This run has no scheduled meals.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Response(build_ics(events, stamp), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="gusteau-meals.ics"'})


class Feedback(BaseModel):
    recipe_id: str = Field(max_length=20)
    label: str = Field(pattern="^(like|dislike)$")
    note: str = Field("", max_length=500)


@app.post("/api/runs/{run_id}/feedback")
async def feedback(run_id: str, body: Feedback, request: Request, user=Depends(member_user), st=Depends(store)):
    await _owned_run(run_id, user, st)
    values = (await request.app.state.runs.graph.aget_state(RunManager._config(run_id))).values or {}
    recipe = next((r for r in values.get("recipes", []) if r["id"] == body.recipe_id), None)
    if not recipe:
        raise HTTPException(404, "That recipe isn't part of this run.")
    await M.add_taste(st, user["uid"], recipe, body.label, body.note.strip())
    return {"ok": True}


# ---------- my data ----------

@app.get("/api/me/constraints")
async def get_constraints(user=Depends(member_user), st=Depends(store)):
    c = await M.load_constraints(st, user["uid"])
    return {"allergies": [{"name": a, "keywords": ", ".join(c["custom"].get(a, []))} for a in c["allergies"]],
            "avoid": c["avoid"]}


class Constraints(BaseModel):
    allergies: dict[str, str] = Field(default_factory=dict, max_length=20)  # name -> "keyword, keyword"
    avoid: list[str] = Field(default_factory=list, max_length=30)


@app.put("/api/me/constraints")
async def put_constraints(body: Constraints, user=Depends(member_user), st=Depends(store)):
    uid, old = user["uid"], await M.load_constraints(st, user["uid"])
    for a in old["allergies"]:
        await M.delete_constraint(st, uid, "allergy", a)
    for x in old["avoid"]:
        await M.delete_constraint(st, uid, "avoid", x)
    for name, line in body.allergies.items():
        await M.put_constraint(st, uid, "allergy", name, [k.strip().lower()[:40] for k in line.split(",") if k.strip()][:20])
    for x in body.avoid:
        await M.put_constraint(st, uid, "avoid", x)
    return {"ok": True}


@app.delete("/api/me")
async def delete_me(request: Request, response: Response, user=Depends(current_user), st=Depends(store),
                    rm: RunManager = Depends(runs)):
    if rm.has_active(user["uid"]):
        raise HTTPException(409, "Stop your current run first.")
    for run_id in await M.delete_user(st, user["uid"]):
        await request.app.state.checkpointer.adelete_thread(run_id)
    clear_session(response)
    return {"ok": True}


# ---------- public evals & admin ----------

@app.get("/api/evals")
async def evals(st=Depends(store)):
    return await summary(st)


@app.get("/api/admin/lessons")
async def lessons(admin=Depends(admin_user), st=Depends(store)):
    return await M.list_lessons(st)


@app.delete("/api/admin/lessons/{lesson_id}")
async def delete_lesson(lesson_id: str, admin=Depends(admin_user), st=Depends(store)):
    await st.adelete(("lessons",), lesson_id)
    return {"ok": True}
