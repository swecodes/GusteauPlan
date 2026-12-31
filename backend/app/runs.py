"""Runs: start, pause for review, approve, edit future steps, stop, rerun from a step. Events go out over SSE."""
import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from langgraph.types import Command

from .evals import judge_run
from .graph import EXECUTOR_NODE, NODE_ORDER, PASS_SCORE, AppState, control
from .memory import constraints_text, save_run
from .perception import PhotoUnavailable, perceive_grocery_image

log = logging.getLogger("gusteau.runs")
ACTIVE = {"planning", "running"}
KEEP_FINISHED_SECONDS = 600
REVIEW_TIMEOUT_SECONDS = 1800  # an unapproved plan stops blocking new runs after 30 min


@dataclass
class RunHandle:
    run_id: str
    user_id: str
    status: str = "planning"  # planning -> review -> running -> done | stopped | error
    events: list[dict] = field(default_factory=list)
    queues: set[asyncio.Queue] = field(default_factory=set)
    task: asyncio.Task | None = None
    since: float = field(default_factory=time.time)

    def publish(self, event: dict):
        event = {**event, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.events.append(event)
        for q in self.queues:
            q.put_nowait(event)


class RunManager:
    def __init__(self, graph, store):
        self.graph, self.store = graph, store
        self.handles: dict[str, RunHandle] = {}

    def get(self, run_id: str, user_id: str) -> RunHandle | None:
        h = self.handles.get(run_id)
        return h if h and h.user_id == user_id else None

    def has_active(self, user_id: str) -> bool:
        now = time.time()
        return any(h.user_id == user_id and (h.status in ACTIVE or
                                             (h.status == "review" and now - h.since < REVIEW_TIMEOUT_SECONDS))
                   for h in self.handles.values())

    def transfer(self, old_user_id: str, new_user_id: str):
        """A guest signed in: their live runs now belong to the account."""
        for h in self.handles.values():
            if h.user_id == old_user_id:
                h.user_id = new_user_id

    @staticmethod
    def _config(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 50}

    # ---------- lifecycle ----------

    async def start(self, user: dict, goal: str, mood: str, image: tuple[bytes, str] | None) -> str:
        run_id = str(uuid.uuid4())
        h = self.handles[run_id] = RunHandle(run_id, user["uid"])
        await save_run(self.store, user["uid"], run_id, goal=goal, status="planning")

        async def go():
            state = AppState(goal=goal, user_id=user["uid"], run_id=run_id, mood=mood)
            if image:
                h.publish({"type": "step_started", "executor": "read_photo"})
                try:
                    state.user_state = await perceive_grocery_image(image[0], image[1], goal)
                    state.perceived = True
                except PhotoUnavailable:
                    return await self._finish(h, "error", "Photo reading is unavailable at the moment. You can try "
                                                          "again after a while, or type your groceries.")
                h.publish({"type": "step_done", "executor": "read_photo", "succeeded": True})
            await self._drive(h, state)

        h.task = asyncio.create_task(go())
        return run_id

    async def approve(self, h: RunHandle, decision: dict):
        h.status = "running"
        await save_run(self.store, h.user_id, h.run_id, status="running")
        h.task = asyncio.create_task(self._drive(h, Command(resume=decision)))

    def edit(self, h: RunHandle, task_id: int, description: str) -> bool:
        return control.request_edit(h.run_id, task_id, description)

    async def stop(self, h: RunHandle):
        if h.task and not h.task.done():
            h.task.cancel()

    async def rerun(self, user: dict, run_id: str, task_id: int, description: str) -> RunHandle:
        """Edit a finished step and run again from it. Later steps rerun too, since they depend on it."""
        config = self._config(run_id)
        values = (await self.graph.aget_state(config)).values
        tasks = values["plan"].tasks
        target = next(t for t in tasks if t.id == task_id)
        rerun_executors = {t.executor for t in tasks if t.id >= task_id}
        update = {
            "plan": values["plan"].model_copy(update={"tasks": [
                t.model_copy(update={"description": description}) if t.id == task_id else t for t in tasks]}),
            "completed_tasks": [r for r in values["completed_tasks"] if r.task_id < task_id],
            "final_output": None,
        }
        if "recipe_search" in rerun_executors:
            update["recipes"] = []
        if "safety_check" in rerun_executors:
            update.update(scores=[], reflections=[], lessons_used=[])
        if "meal_schedule" in rerun_executors:
            update["calendar_events"] = []
        prev_node = NODE_ORDER[NODE_ORDER.index(EXECUTOR_NODE[target.executor]) - 1]
        await self.graph.aupdate_state(config, update, as_node=prev_node)
        control.reset_from(run_id, task_id)

        h = self.handles[run_id] = RunHandle(run_id, user["uid"], status="running")
        await save_run(self.store, user["uid"], run_id, status="running")
        h.task = asyncio.create_task(self._drive(h, None))
        return h

    # ---------- driving the graph ----------

    async def _drive(self, h: RunHandle, graph_input):
        config = self._config(h.run_id)
        try:
            async for mode, chunk in self.graph.astream(graph_input, config, stream_mode=["custom", "updates"]):
                if mode == "custom":
                    h.publish(chunk)
                elif "__interrupt__" in chunk:
                    h.status, h.since = "review", time.time()
                    await save_run(self.store, h.user_id, h.run_id, status="review")
                    h.publish({"type": "review", **chunk["__interrupt__"][0].value})
                    return
            values = (await self.graph.aget_state(config)).values
            await self._finish(h, "done", None, values)
        except asyncio.CancelledError:
            await self._finish(h, "stopped", "The run was stopped. Finished steps are kept.")
        except Exception:
            log.exception("run %s failed", h.run_id)
            await self._finish(h, "error", "Something went wrong during this run. Please try again later.")

    async def _finish(self, h: RunHandle, status: str, message: str | None, values: dict | None = None):
        h.status = status
        fields = {"status": status}
        if values:
            fields["recipes"] = [r["name"] for r in values.get("recipes", [])]
            h.publish({"type": "final", **public_result(values)})
            asyncio.create_task(self._judge(values))
        else:
            h.publish({"type": status, "message": message})
        await save_run(self.store, h.user_id, h.run_id, **fields)
        control.forget(h.run_id)
        for q in h.queues:
            q.put_nowait(None)
        asyncio.get_running_loop().call_later(KEEP_FINISHED_SECONDS, self._drop, h.run_id, h)

    def _drop(self, run_id: str, h: RunHandle):
        if self.handles.get(run_id) is h:
            del self.handles[run_id]

    async def _judge(self, values: dict):
        """Online eval in the background: 2 LLM calls (jury), on the judge key and Groq."""
        scores = values.get("scores") or []
        try:
            await judge_run(self.store, values["goal"], constraints_text(values["constraints"]),
                            values.get("final_output") or "", scores[0] >= PASS_SCORE if scores else None)
        except Exception:
            log.exception("online eval failed")

    async def events(self, h: RunHandle):
        """SSE stream: replays past events, then live ones. A comment line every 15s keeps proxies from closing it."""
        q: asyncio.Queue = asyncio.Queue()
        for e in h.events:
            q.put_nowait(e)
        if h.status not in ACTIVE and h.status != "review":
            q.put_nowait(None)
        h.queues.add(q)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    break
                yield f"data: {json.dumps(event, default=str)}\n\n"
        finally:
            h.queues.discard(q)


def public_result(values: dict) -> dict:
    """What the browser gets back for a finished run."""
    plan = values.get("plan")
    return {
        "final_output": values.get("final_output"),
        "plan": plan.model_dump() if plan else None,
        "steps": [r.model_dump() for r in values.get("completed_tasks", [])],
        "recipes": [{k: r.get(k) for k in ("id", "name", "cuisine", "category", "source", "image", "ingredients")}
                    for r in values.get("recipes", [])],
        "calendar_events": [{k: e[k] for k in ("title", "start", "end", "google_calendar_url")}
                            for e in values.get("calendar_events", [])],
        "safety_scores": values.get("scores", []),
    }
