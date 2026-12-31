"""Long-term memory in the Postgres store.

constraints  ("users", uid, "constraints")  allergies, confirmed keyword lists, excluded foods. No vectors, always loaded in full.
taste        ("users", uid, "taste")        liked / disliked recipes with the user's note. Has vectors, searched by similarity.
runs         ("users", uid, "runs")         run history for the user's past-runs list.
lessons      ("lessons",)                   general safety lessons shared across users. Indexed by the store (pgvector).
usage        ("usage", YYYY-MM-DD)          daily run counters for the caps.
evals        ("evals",)                     online jury scores. No user id, no request text.
"""
import math
import uuid
from datetime import date, datetime, timezone

from langgraph.store.base import BaseStore

from .llm import embeddings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ns(uid: str, kind: str) -> tuple[str, ...]:
    return ("users", uid, kind)


async def _all(store: BaseStore, ns: tuple[str, ...], limit: int = 500) -> list:
    return await store.asearch(ns, limit=limit)


# ---------- constraints ----------

async def load_constraints(store: BaseStore, uid: str) -> dict:
    allergies, avoid, custom = [], [], {}
    for item in await _all(store, _ns(uid, "constraints")):
        v = item.value
        if v["kind"] == "allergy":
            allergies.append(v["name"])
            if v.get("keywords"):
                custom[v["name"]] = v["keywords"]
        else:
            avoid.append(v["name"])
    return {"allergies": allergies, "avoid": avoid, "custom": custom}


async def put_constraint(store: BaseStore, uid: str, kind: str, name: str, keywords: list[str] | None = None):
    name = name.strip().lower()[:60]
    await store.aput(_ns(uid, "constraints"), f"{kind}:{name}",
                     {"kind": kind, "name": name, "keywords": keywords or []}, index=False)


async def delete_constraint(store: BaseStore, uid: str, kind: str, name: str):
    await store.adelete(_ns(uid, "constraints"), f"{kind}:{name.strip().lower()}")


def constraints_text(c: dict) -> str:
    lines = [f"allergic to {a}" + (f" (watch for: {', '.join(c['custom'][a])})" if a in c["custom"] else "")
             for a in c["allergies"]]
    lines += [f"does not eat {x}" for x in c["avoid"]]
    return "\n".join(lines) or "none"


# ---------- taste ----------

def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def recipe_text(recipe: dict) -> str:
    names = ", ".join(i["name"] for i in recipe.get("ingredients", [])[:12])
    return f"{recipe.get('name')}, {recipe.get('cuisine')}, {recipe.get('category')}. Ingredients: {names}"


async def add_taste(store: BaseStore, uid: str, recipe: dict, label: str, note: str):
    text = recipe_text(recipe) + (f". {'Liked' if label == 'like' else 'Disliked'}: {note}" if note else "")
    vec = await embeddings().aembed_query(text)  # 1 embedding call
    await store.aput(_ns(uid, "taste"), str(uuid.uuid4()),
                     {"text": text, "label": label, "recipe_id": recipe.get("id"), "vec": vec, "created": _now()},
                     index=False)


async def taste_items(store: BaseStore, uid: str) -> list[dict]:
    return [i.value for i in await _all(store, _ns(uid, "taste"), limit=200)]


def top_taste(taste: list[dict], query_vec: list[float], k: int = 5) -> list[dict]:
    return sorted(taste, key=lambda t: cosine(t["vec"], query_vec), reverse=True)[:k]


# ---------- runs ----------

async def save_run(store: BaseStore, uid: str, run_id: str, **fields):
    ns = _ns(uid, "runs")
    old = await store.aget(ns, run_id)
    await store.aput(ns, run_id, {**(old.value if old else {"created": _now()}), **fields}, index=False)


async def get_run(store: BaseStore, uid: str, run_id: str) -> dict | None:
    item = await store.aget(_ns(uid, "runs"), run_id)
    return item.value if item else None


async def list_runs(store: BaseStore, uid: str) -> list[dict]:
    runs = [{"run_id": i.key, **i.value} for i in await _all(store, _ns(uid, "runs"))]
    return sorted(runs, key=lambda r: r["created"], reverse=True)


# ---------- lessons ----------

async def search_lessons(store: BaseStore, query: str, k: int = 3) -> list[str]:
    return [i.value["text"] for i in await store.asearch(("lessons",), query=query, limit=k)]  # 1 embedding call


async def add_lesson(store: BaseStore, text: str, max_lessons: int):
    if len(await _all(store, ("lessons",), limit=max_lessons)) >= max_lessons:
        return
    await store.aput(("lessons",), str(uuid.uuid4()), {"text": text, "created": _now()})  # embedded by the store


async def list_lessons(store: BaseStore) -> list[dict]:
    return [{"id": i.key, **i.value} for i in await _all(store, ("lessons",))]


# ---------- usage caps ----------

class CapReached(Exception):
    pass


async def count_run(store: BaseStore, uid: str, per_user: int, per_site: int):
    ns = ("usage", date.today().isoformat())
    user, site = await store.aget(ns, uid), await store.aget(ns, "_site")
    used_user = user.value["count"] if user else 0
    used_site = site.value["count"] if site else 0
    if used_user >= per_user:
        raise CapReached(f"You've used your {per_user} runs for today. Try again tomorrow.")
    if used_site >= per_site:
        raise CapReached("The site has reached today's run limit. Try again tomorrow.")
    await store.aput(ns, uid, {"count": used_user + 1}, index=False)
    await store.aput(ns, "_site", {"count": used_site + 1}, index=False)


async def trials_used(store: BaseStore, uid: str) -> int:
    item = await store.aget(("trials",), uid)
    return item.value["count"] if item else 0


async def count_trial(store: BaseStore, uid: str, per_guest: int, guests_per_day: int, per_site: int):
    """A guest's run: their lifetime trials, the guests' daily share, and the site total."""
    ns = ("usage", date.today().isoformat())
    used = await trials_used(store, uid)
    guests, site = await store.aget(ns, "_guests"), await store.aget(ns, "_site")
    used_guests = guests.value["count"] if guests else 0
    used_site = site.value["count"] if site else 0
    if used >= per_guest:
        raise CapReached(f"You've used your {per_guest} free runs. Sign in to plan more.")
    if used_guests >= guests_per_day or used_site >= per_site:
        raise CapReached("Today's free runs are used up. Sign in to plan, or try again tomorrow.")
    await store.aput(("trials",), uid, {"count": used + 1}, index=False)
    await store.aput(ns, "_guests", {"count": used_guests + 1}, index=False)
    await store.aput(ns, "_site", {"count": used_site + 1}, index=False)


async def move_guest_runs(store: BaseStore, guest_uid: str, uid: str):
    """On sign-in: the guest's runs join the account; what the guest left behind (allergies from requests) is removed."""
    for item in await _all(store, _ns(guest_uid, "runs")):
        await store.aput(_ns(uid, "runs"), item.key, item.value, index=False)
        await store.adelete(_ns(guest_uid, "runs"), item.key)
    for item in await _all(store, _ns(guest_uid, "constraints")):
        await store.adelete(_ns(guest_uid, "constraints"), item.key)


# ---------- delete my data ----------

async def delete_user(store: BaseStore, uid: str) -> list[str]:
    """Deletes constraints, taste and run history. Returns run ids so their checkpoints can be deleted too."""
    run_ids = [r["run_id"] for r in await list_runs(store, uid)]
    for kind in ("constraints", "taste", "runs"):
        for item in await _all(store, _ns(uid, kind)):
            await store.adelete(_ns(uid, kind), item.key)
    return run_ids
