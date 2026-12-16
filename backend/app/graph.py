"""The agent graph: startup -> planner -> review (pause) -> recipe search -> safety (reflexion) -> grocery -> schedule -> finish.

LLM calls per node are noted in each docstring. Embedding calls are noted separately.
"""
import copy
import json
import time
from typing import Literal

from langchain.agents import create_agent
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from mcp import Client
from pydantic import BaseModel, Field

from . import agents as P
from .config import get_settings
from .llm import embeddings, fallback_middleware, primary_model, structured_model, text_model
from .memory import (add_lesson, constraints_text, cosine, load_constraints, put_constraint, recipe_text,
                     search_lessons, taste_items, top_taste)
from .perception import RecipeUser, perceive_text, propose_keywords
from .tools import BUILT_IN, _canonical, recipe_server

ExecutorName = Literal["recipe_search", "safety_check", "grocery_list", "meal_schedule"]
MAX_RETRIES = 1
PASS_SCORE = 4
CANDIDATE_POOL = 10


class Task(BaseModel):
    id: int = Field(description="Task number, starting at 1, in the order the tasks should run")
    description: str = Field(description="What this should do, in one short sentence")
    executor: ExecutorName = Field(description="The executor agent that should perform this task")


class Plan(BaseModel):
    tasks: list[Task] = Field(default_factory=list, description="The user's goal broken into ordered tasks")


class TaskResult(BaseModel):
    task_id: int
    succeeded: bool = True
    output: str
    model: str = ""  # which model gave the final answer for this step (shows fallbacks)
    switch_reason: str = ""  # "rate limit" or "error" when a backup model answered
    seconds: float = 0


class Judgement(BaseModel):
    score: int = Field(ge=1, le=5, description="1 = unsafe or wrong, 5 = fully safe and correct")
    critique: str = Field(description="What is wrong or missing in the output, in one or two sentences")


class AppState(BaseModel):
    goal: str
    user_id: str
    run_id: str
    mood: str = ""
    perceived: bool = False  # True when a grocery photo was already read before the graph started
    user_state: RecipeUser = Field(default_factory=RecipeUser)
    constraints: dict = Field(default_factory=dict)
    keyword_proposals: dict[str, list[str]] = Field(default_factory=dict)
    plan: Plan = Field(default_factory=Plan)
    completed_tasks: list[TaskResult] = Field(default_factory=list)
    recipes: list[dict] = Field(default_factory=list)
    calendar_events: list[dict] = Field(default_factory=list)
    scores: list[int] = Field(default_factory=list)
    reflections: list[str] = Field(default_factory=list)
    lessons_used: list[str] = Field(default_factory=list)
    final_output: str | None = None


# ---------- run control: edits to future steps while the run is going ----------

class RunControl:
    """Single-process registry. A step's text can be edited until that step starts."""

    def __init__(self):
        self.edits: dict[str, dict[int, str]] = {}
        self.started: dict[str, set[int]] = {}

    def request_edit(self, run_id: str, task_id: int, description: str) -> bool:
        if task_id in self.started.get(run_id, set()):
            return False
        self.edits.setdefault(run_id, {})[task_id] = description
        return True

    def start(self, run_id: str, task: Task) -> Task:
        self.started.setdefault(run_id, set()).add(task.id)
        if (new := self.edits.get(run_id, {}).pop(task.id, None)) is not None:
            task = task.model_copy(update={"description": new})
        return task

    def reset_from(self, run_id: str, task_id: int):
        self.started[run_id] = {t for t in self.started.get(run_id, set()) if t < task_id}

    def forget(self, run_id: str):
        self.edits.pop(run_id, None)
        self.started.pop(run_id, None)


control = RunControl()


# ---------- tools: the notebook's MCP adapter, plus per-run injection ----------

TOOL_SPECS: dict = {}


async def load_tool_specs():
    async with Client(recipe_server) as client:  # in-process MCP: no network port is opened
        for t in (await client.list_tools()).tools:
            TOOL_SPECS[t.name] = t


async def call_mcp(name: str, arguments: dict) -> dict:
    async with Client(recipe_server) as client:
        result = await client.call_tool(name, arguments)
    text = "\n".join(b.text for b in result.content if b.type == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"error": text[:300]}


def _tool_summary(name: str, result: dict) -> str:
    """One line per tool call for the run log. Never includes keys or request URLs."""
    if "error" in result:
        return f"error: {str(result['error'])[:120]}"
    if name == "search_recipes":
        recipes = result.get("recipes", [])
        return f"{len(recipes)} recipes" + (": " + ", ".join(r["name"] for r in recipes[:5]) if recipes else "")
    if name == "check_allergens":
        return f"{result['recipe']}: " + ("no conflicts" if result["safe"] else ", ".join(result["conflicts"]))
    if name == "calculate_grocery_list":
        return f"{len(result.get('grocery_list', []))} items to buy"
    if name == "get_nutrition":
        return f"nutrition for {len(result.get('nutrition', {}))} ingredients"
    if name == "create_meal_schedule":
        return f"{len(result.get('events', []))} calendar events"
    return "done"


def mcp_tool(name: str, hidden: tuple[str, ...] = (), before=None, after=None, emit=None) -> StructuredTool:
    """Wrap an MCP tool for LangChain. `hidden` args are removed from what the LLM sees and filled by `before`.
    `emit` is the node's stream writer, so each tool call shows up live in the run log."""
    spec = TOOL_SPECS[name]
    schema = copy.deepcopy(spec.input_schema)
    for h in hidden:
        schema["properties"].pop(h, None)
        if h in schema.get("required", []):
            schema["required"].remove(h)

    async def call(**arguments):
        if before:
            arguments = before(arguments)
        result = await call_mcp(name, arguments)
        if emit:
            emit({"type": "tool", "name": name, "summary": _tool_summary(name, result)})
        if after:
            result = await after(arguments, result)
        return json.dumps(result)

    return StructuredTool(name=name, description=spec.description or "", args_schema=schema, coroutine=call)


# ---------- helpers ----------

def _context(state: AppState) -> str:
    return (f"goal: {state.goal}\n\nUser state:\n{state.user_state.model_dump_json(indent=2)}\n\n"
            f"Saved user memories:\n{constraints_text(state.constraints)}")


def _next_task(state: AppState, executor: str) -> Task | None:
    done = {r.task_id for r in state.completed_tasks}
    return next((t for t in state.plan.tasks if t.executor == executor and t.id not in done), None)


def _earlier(state: AppState) -> str:
    return "\n".join(f"Task {r.task_id} ({'ok' if r.succeeded else 'failed'}): {r.output}"
                     for r in state.completed_tasks) or "none"


def _emit(kind: str, **data):
    get_stream_writer()({"type": kind, **data})


class FallbackWatcher(AsyncCallbackHandler):
    """Remembers why a model call failed, so the UI can say a backup model took over after a rate limit."""

    def __init__(self):
        self.reason = ""

    async def on_llm_error(self, error: BaseException, **kwargs):
        text = str(error).lower()
        if any(k in text for k in ("429", "resource_exhausted", "rate limit", "rate_limit", "quota")):
            self.reason = "rate limit"
        elif not self.reason:
            self.reason = "error"


def _watched(watcher: FallbackWatcher) -> dict:
    """The node's own callbacks plus the watcher, so tracing keeps working."""
    callbacks = ensure_config().get("callbacks")
    if callbacks is None:
        callbacks = [watcher]
    elif isinstance(callbacks, list):
        callbacks = [*callbacks, watcher]
    else:
        callbacks = callbacks.copy()
        callbacks.add_handler(watcher, inherit=True)
    return {"callbacks": callbacks, "recursion_limit": 25}


async def _run_agent(agent, content: str) -> tuple[str, str, str]:
    """Returns the answer, the model that wrote it, and why the primary model was skipped (empty if it wasn't)."""
    watcher = FallbackWatcher()
    result = await agent.ainvoke({"messages": [{"role": "user", "content": content}]}, _watched(watcher))
    last = result["messages"][-1]
    model = last.response_metadata.get("model_name", "")
    switched = bool(model) and model != get_settings().agent_model
    return last.text, model, watcher.reason if switched else ""


def _agent(tools: list, prompt: str, name: str):
    return create_agent(model=primary_model(), tools=tools, system_prompt=prompt,
                        middleware=[fallback_middleware()], name=name)


async def _execute(state: AppState, executor: str, build) -> AppState:
    """Shared executor flow: pick task, apply pending edit, run, record. `build(task)` returns (agent, extra_context)."""
    task = _next_task(state, executor)
    if task is None:
        return state
    task = control.start(state.run_id, task)
    state.plan.tasks = [task if t.id == task.id else t for t in state.plan.tasks]
    _emit("step_started", task_id=task.id, executor=executor, description=task.description)
    agent, extra = await build(task)
    content = f"{_context(state)}{extra}\n\nYour task: {task.description}\n\nResults from earlier tasks:\n{_earlier(state)}"
    start, model, reason = time.monotonic(), "", ""
    try:
        (output, model, reason), ok = await _run_agent(agent, content), True
    except Exception as e:
        output, ok = f"This step failed ({type(e).__name__}).", False
    seconds = round(time.monotonic() - start, 1)
    state.completed_tasks.append(TaskResult(task_id=task.id, succeeded=ok, output=output, model=model,
                                            switch_reason=reason, seconds=seconds))
    _emit("step_done", task_id=task.id, executor=executor, succeeded=ok, output=output, model=model,
          switch_reason=reason, seconds=seconds)
    return state


# ---------- nodes ----------

async def startup_node(state: AppState, runtime: Runtime) -> AppState:
    """LLM calls: 1 (text perception, skipped if a photo was already read) + 1 if a new allergy needs keywords."""
    _emit("step_started", executor="perceive")
    if not state.perceived:
        state.user_state = await perceive_text(state.goal)
    store = runtime.store
    saved = await load_constraints(store, state.user_id)
    for a in state.user_state.allergies:
        if a.strip().lower() not in saved["allergies"]:
            await put_constraint(store, state.user_id, "allergy", a)
    for x in state.user_state.excluded_ingredients:
        if x.strip().lower() not in saved["avoid"]:
            await put_constraint(store, state.user_id, "avoid", x)
    state.constraints = await load_constraints(store, state.user_id)
    unknown = [a for a in state.constraints["allergies"]
               if _canonical(a) not in BUILT_IN and a not in state.constraints["custom"]]
    if unknown:
        state.keyword_proposals = await propose_keywords(unknown)
    _emit("step_done", executor="perceive", succeeded=True)
    return state


async def planner_node(state: AppState) -> AppState:
    """LLM calls: 1."""
    _emit("step_started", executor="planner")
    state.plan = await structured_model(Plan).ainvoke(
        [{"role": "system", "content": P.PLANNER_PROMPT}, {"role": "user", "content": _context(state)}])
    _emit("step_done", executor="planner", succeeded=True)
    return state


async def review_node(state: AppState, runtime: Runtime) -> AppState:
    """No LLM calls. Pauses until the user approves (and maybe edits) the plan and confirms allergy keywords."""
    decision = interrupt({"plan": state.plan.model_dump(), "keyword_proposals": state.keyword_proposals})
    edited = decision.get("tasks") or [t.model_dump() for t in state.plan.tasks]
    state.plan = Plan(tasks=[Task(id=i, executor=t["executor"], description=t["description"])
                             for i, t in enumerate(edited, start=1)])
    for allergy, keywords in decision.get("keywords", {}).items():
        await put_constraint(runtime.store, state.user_id, "allergy", allergy, keywords)
    state.constraints = await load_constraints(runtime.store, state.user_id)
    return state


async def recipe_search_node(state: AppState, runtime: Runtime) -> AppState:
    """LLM calls: 2-3 (agent loop). Embedding calls: 0-2 (only if the user has taste memory or set a mood)."""
    taste = await taste_items(runtime.store, state.user_id)
    vectors: dict[str, list[float]] = {}
    if taste or state.mood:
        queries = [state.goal] + ([state.mood] if state.mood else [])
        vecs = await embeddings().aembed_documents(queries)
        vectors = {"goal": vecs[0], **({"mood": vecs[1]} if state.mood else {})}

    requested = {"n": 5}
    emit = get_stream_writer()

    def before(args: dict) -> dict:
        requested["n"] = args.get("max_results", 5)
        return {**args, "max_results": CANDIDATE_POOL}

    async def after(args: dict, result: dict) -> dict:
        recipes = result.get("recipes") or []
        reranked = bool(recipes) and bool(taste or state.mood)
        if reranked:
            recipes = await rerank(recipes, args.get("ingredients") or [], taste, vectors.get("mood"))
        result["recipes"] = recipes[:requested["n"]]
        if recipes:
            how = "after ranking by your past feedback and mood" if reranked else "with the most matching ingredients"
            emit({"type": "note", "text": f"Kept {len(result['recipes'])} {how}"})
        state.recipes = result["recipes"]
        return result

    async def build(task):
        tools = [mcp_tool("search_recipes", before=before, after=after, emit=emit), mcp_tool("get_nutrition", emit=emit)]
        extra = ""
        if taste and "goal" in vectors:
            lines = [f"- {'liked' if t['label'] == 'like' else 'disliked'}: {t['text']}"
                     for t in top_taste(taste, vectors["goal"])]
            extra = "\n\nPast feedback from this user (most relevant first):\n" + "\n".join(lines)
        return _agent(tools, P.RECIPE_SEARCH_PROMPT, "recipe_search_agent"), extra

    return await _execute(state, "recipe_search", build)


async def rerank(recipes: list[dict], query_ingredients: list[str], taste: list[dict],
                 mood_vec: list[float] | None) -> list[dict]:
    """Netflix-style re-rank: ingredient match + closeness to likes - closeness to dislikes + closeness to mood.
    1 embedding call for the candidate recipes."""
    vecs = await embeddings().aembed_documents([recipe_text(r) for r in recipes])
    likes = [t["vec"] for t in taste if t["label"] == "like"]
    dislikes = [t["vec"] for t in taste if t["label"] == "dislike"]
    n_query = max(len(query_ingredients), 1)

    def score(i: int) -> float:
        v = vecs[i]
        s = recipes[i]["matched_user_ingredients"] / n_query
        s += max((cosine(v, l) for l in likes), default=0.0)
        s -= max((cosine(v, d) for d in dislikes), default=0.0)
        s += cosine(v, mood_vec) if mood_vec else 0.0
        return s

    order = sorted(range(len(recipes)), key=score, reverse=True)
    return [recipes[i] for i in order]


async def safety_node(state: AppState, runtime: Runtime) -> AppState:
    """Reflexion. LLM calls: agent 2-4 + judge 1; on a low score, + reflection 1 + retry 2-4 + judge 1,
    + 1 to write a lesson if the retry scored higher. Embedding calls: 1 (lesson search) if lessons exist."""
    task = _next_task(state, "safety_check")
    if task is None:
        return state
    task = control.start(state.run_id, task)
    _emit("step_started", task_id=task.id, executor="safety_check", description=task.description)
    store, c = runtime.store, state.constraints

    def before(args: dict) -> dict:
        # Saved allergies, exclusions and confirmed keyword lists are always applied, whatever the LLM passes.
        return {**args,
                "allergies": sorted(set(args.get("allergies", [])) | set(c["allergies"]) | set(state.user_state.allergies)),
                "excluded_ingredients": sorted(set(args.get("excluded_ingredients", [])) | set(c["avoid"])
                                               | set(state.user_state.excluded_ingredients)),
                "custom_allergens": c["custom"]}

    agent = _agent([mcp_tool("check_allergens", hidden=("custom_allergens",), before=before, emit=get_stream_writer())],
                   P.SAFETY_CHECK_PROMPT, "safety_check_agent")
    if await store.asearch(("lessons",), limit=1):
        state.lessons_used = await search_lessons(store, task.description)
    lessons = "\n".join(f"- {l}" for l in state.lessons_used) or "none"
    judge = structured_model(Judgement)
    start, model, reason = time.monotonic(), "", ""

    for attempt in range(MAX_RETRIES + 1):
        memory = "\n".join(state.reflections) or "none"
        content = (f"{_context(state)}\n\nYour task: {task.description}\n\nResults from earlier tasks:\n{_earlier(state)}"
                   f"\n\nLessons from past runs:\n{lessons}\n\nYour reflections on previous attempts:\n{memory}")
        try:
            output, model, reason = await _run_agent(agent, content)
        except Exception as e:
            output = f"This step failed ({type(e).__name__})."
        judgement = await judge.ainvoke([{"role": "system", "content": P.JUDGE_PROMPT},
                                         {"role": "user", "content": f"{_context(state)}\n\nTask: {task.description}\n\nAgent output:\n{output}"}])
        state.scores.append(judgement.score)
        _emit("judge", task_id=task.id, attempt=attempt + 1, score=judgement.score, critique=judgement.critique)
        if judgement.score >= PASS_SCORE or attempt == MAX_RETRIES:
            break
        reflection = await text_model().ainvoke(
            f"You are the safety check agent. Reflect on your last answer and the judge's feedback. In two sentences, "
            f"say what you got wrong and exactly what you will do differently next time.\n\nYour answer:\n{output}\n\n"
            f"Judge score: {judgement.score}/5\nJudge critique: {judgement.critique}")
        state.reflections.append(reflection.text)
        _emit("retry", task_id=task.id, attempt=attempt + 2)

    if len(state.scores) > 1 and state.scores[-1] > state.scores[0]:
        lesson = await text_model().ainvoke(P.LESSON_PROMPT.format(reflection=state.reflections[-1]))
        await add_lesson(store, lesson.text.strip()[:300], get_settings().max_lessons)
        _emit("note", text="Saved a new safety lesson for future runs")

    ok = state.scores[-1] >= PASS_SCORE
    seconds = round(time.monotonic() - start, 1)
    state.completed_tasks.append(TaskResult(task_id=task.id, succeeded=ok, output=output, model=model,
                                            switch_reason=reason, seconds=seconds))
    _emit("step_done", task_id=task.id, executor="safety_check", succeeded=ok, output=output, scores=state.scores,
          model=model, switch_reason=reason, seconds=seconds)
    return state


async def grocery_node(state: AppState) -> AppState:
    """LLM calls: 2 (agent loop)."""
    async def build(task):
        return _agent([mcp_tool("calculate_grocery_list", emit=get_stream_writer())], P.GROCERY_LIST_PROMPT,
                      "grocery_list_agent"), ""
    return await _execute(state, "grocery_list", build)


async def schedule_node(state: AppState) -> AppState:
    """LLM calls: 0-2 (only when the plan has a scheduling step)."""
    async def after(args: dict, result: dict) -> dict:
        state.calendar_events = result.get("events", [])
        return {"events": [{"title": e["title"], "start": e["start"]} for e in state.calendar_events]} \
            if state.calendar_events else result

    async def build(task):
        return _agent([mcp_tool("create_meal_schedule", after=after, emit=get_stream_writer())],
                      P.meal_schedule_prompt(), "meal_scheduler_agent"), ""
    return await _execute(state, "meal_schedule", build)


async def finish_node(state: AppState) -> AppState:
    """LLM calls: 1."""
    _emit("step_started", executor="finish")
    results = "\n\n".join(f"Task {r.task_id} ({'ok' if r.succeeded else 'failed'}): {r.output}" for r in state.completed_tasks)
    response = await text_model().ainvoke(P.FINISH_PROMPT.format(goal=state.goal, results=results))
    state.final_output = response.text
    _emit("step_done", executor="finish", succeeded=True)
    return state


NODE_ORDER = ["startup_node", "planner_node", "review_node", "recipe_search_node", "safety_check_node",
              "grocery_list_node", "meal_schedule_node", "finish_node"]
EXECUTOR_NODE = {"recipe_search": "recipe_search_node", "safety_check": "safety_check_node",
                 "grocery_list": "grocery_list_node", "meal_schedule": "meal_schedule_node"}


def serializer() -> JsonPlusSerializer:
    """Checkpoints may only load our own state classes, nothing else."""
    return JsonPlusSerializer(allowed_msgpack_modules=[
        ("app.perception", "RecipeUser"), ("app.graph", "Plan"), ("app.graph", "Task"), ("app.graph", "TaskResult")])


def build_graph() -> StateGraph:
    graph = StateGraph(AppState)
    for name, fn in zip(NODE_ORDER, [startup_node, planner_node, review_node, recipe_search_node, safety_node,
                                     grocery_node, schedule_node, finish_node]):
        graph.add_node(name, fn)
    graph.add_edge(START, NODE_ORDER[0])
    for a, b in zip(NODE_ORDER, NODE_ORDER[1:]):
        graph.add_edge(a, b)
    graph.add_edge(NODE_ORDER[-1], END)
    return graph
