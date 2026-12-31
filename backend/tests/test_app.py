import asyncio
import json

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from app import auth, memory, tools
from app.graph import serializer
from app.main import app, setup_app

ORIGIN = {"origin": "http://localhost:5173"}


def cookie(uid="u1"):
    return {"cookie": f"{auth.COOKIE}={auth._serializer().dumps({'uid': uid, 'name': 'Shwetha'})}"}


@pytest.fixture
async def client(fakes):
    store = InMemoryStore(index={"dims": 16, "embed": fakes, "fields": ["text"]})
    await setup_app(app, store, InMemorySaver(serde=serializer()))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def wait_for(rm, run_id, status, timeout=10):
    for _ in range(timeout * 20):
        h = rm.handles.get(run_id)
        if h and h.status == status:
            return h
        await asyncio.sleep(0.05)
    raise AssertionError(f"run never reached {status}: {rm.handles.get(run_id) and rm.handles[run_id].events}")


# ---------- tools ----------

def test_grocery_list_counts_every_recipe():
    out = tools.calculate_grocery_list([
        {"name": "a", "ingredients": [{"name": "chicken", "measure": "200g"}, {"name": "salt", "measure": "pinch"}], "times_cooked": 2},
        {"name": "b", "ingredients": [{"name": "chicken", "measure": "1 lb"}, {"name": "oil", "measure": "2 tbsp"}]},
    ], ["salt"])
    items = {g["item"]: g for g in out["grocery_list"]}
    assert items["chicken"]["quantity"] == 853.6  # 400g + 453.6g: second recipe is no longer skipped
    assert items["oil"]["quantity"] == 29.6
    assert "salt" not in items and out["check_pantry"] == []


def test_allergens_aliases_eu_and_custom():
    out = tools.check_allergens("x", ["egg yolks", "eggplant", "celery salt", "wholegrain mustard", "piccalilli"],
                                allergies=["eggs", "celery"], custom_allergens={"mustard": ["mustard", "piccalilli"]})
    assert out["safe"] is False
    assert "egg yolks (allergy:egg)" in out["conflicts"] and not any("eggplant" in c for c in out["conflicts"])
    assert "celery salt (allergy:celery)" in out["conflicts"]
    assert "piccalilli (allergy:mustard)" in out["conflicts"]


def test_unsafe_links_are_replaced():
    recipe = tools._format_recipe(conftest_meal(), 1)
    assert recipe["source"] == "https://www.themealdb.com/meal/1"


def conftest_meal():
    from conftest import MEALS
    return MEALS["1"]


def test_schedule_links_and_ics():
    out = tools.create_meal_schedule([{"date": "2026-12-14", "start_time": "12:30", "meal_type": "lunch",
                                       "recipe_name": "Rice, beans; chili", "recipe_link": "javascript:x"}])
    e = out["events"][0]
    assert e["google_calendar_url"].startswith("https://calendar.google.com/calendar/render?action=TEMPLATE")
    assert "javascript" not in e["details"]
    ics = tools.build_ics(out["events"], "20261208T000000Z")
    assert "SUMMARY:Lunch: Rice\\, beans\\; chili" in ics and ics.endswith("END:VCALENDAR\r\n")
    assert tools.create_meal_schedule([{"date": "14/12", "start_time": "noon", "meal_type": "lunch",
                                        "recipe_name": "x"}])["error"].startswith("Bad date")


def test_nutrition_errors_never_leak_the_key(monkeypatch):
    import requests

    def boom(url, params):
        raise requests.HTTPError(f"403 for url {url}?api_key={params['api_key']}")
    monkeypatch.setattr(tools, "_cached_get", boom)
    out = tools.get_nutrition(["spinach raw"])
    assert "test" not in json.dumps(out) and out["failed_lookups"] == ["spinach raw: lookup failed"]


# ---------- security ----------

async def test_csrf_and_auth(client):
    assert (await client.post("/api/runs", data={"goal": "x"}, headers=cookie())).status_code == 403  # no origin
    assert (await client.post("/api/runs", data={"goal": "x"},
                              headers={**cookie(), "origin": "https://evil.example"})).status_code == 403
    assert (await client.post("/api/runs", data={"goal": "x"}, headers=ORIGIN)).status_code == 401  # no cookie
    assert (await client.get("/api/me", headers={"cookie": f"{auth.COOKIE}=forged"})).status_code == 401
    assert (await client.post("/api/auth/google", json={"credential": "not-a-token"}, headers=ORIGIN)).status_code in (401, 503)  # 503 when Google is unreachable
    assert (await client.get("/api/admin/lessons", headers=cookie())).status_code == 403
    assert (await client.get("/api/admin/lessons", headers=cookie("admin-1"))).status_code == 200
    assert (await client.get("/docs")).status_code == 404


async def test_upload_checks_real_file_type(client):
    r = await client.post("/api/runs", data={"goal": "what can I cook"}, headers={**cookie(), **ORIGIN},
                          files={"image": ("groceries.jpg", b"not really an image", "image/jpeg")})
    assert r.status_code == 415


# ---------- full run ----------

async def test_full_run_review_edit_feedback_rerun_delete(client):
    from conftest import JUDGE_SCORES
    JUDGE_SCORES.extend([3, 5])  # first safety attempt fails, retry passes -> a lesson is saved
    rm = app.state.runs
    h = {**cookie(), **ORIGIN}

    r = await client.post("/api/runs", data={"goal": "Chicken and rice lunch, I'm allergic to kiwi and gluten",
                                             "mood": "comforting"}, headers=h)
    run_id = r.json()["run_id"]
    review = await wait_for(rm, run_id, "review")
    assert (await client.post("/api/runs", data={"goal": "again"}, headers=h)).status_code == 409  # one at a time
    payload = next(e for e in review.events if e["type"] == "review")
    assert [t["executor"] for t in payload["plan"]["tasks"]] == ["recipe_search", "safety_check", "grocery_list", "meal_schedule"]
    assert payload["keyword_proposals"] == {"kiwi": ["kiwi", "kiwifruit"]}  # gluten is built in, kiwi isn't
    tasks = [{"executor": t["executor"], "description": t["description"]} for t in payload["plan"]["tasks"]]
    tasks[2]["description"] = "Build the grocery list for 2 servings"
    assert (await client.post(f"/api/runs/{run_id}/approve", headers=h,
                              json={"tasks": tasks, "keywords": {"kiwi": "kiwi, kiwifruit, chinese gooseberry"}})).status_code == 200

    done = await wait_for(rm, run_id, "done")
    final = next(e for e in done.events if e["type"] == "final")
    assert final["final_output"] == "Final plan text."
    assert final["safety_scores"] == [3, 5]
    assert final["plan"]["tasks"][2]["description"] == "Build the grocery list for 2 servings"
    assert final["calendar_events"][0]["google_calendar_url"].startswith("https://calendar.google.com")
    assert all(r_["source"].startswith("https://") for r_ in final["recipes"])
    safety = next(s for s in final["steps"] if s["task_id"] == 2)
    assert "kiwi slices (allergy:kiwi)" in safety["output"] and "soy sauce (allergy:gluten)" in safety["output"]

    kinds_live = [e["type"] for e in done.events]
    assert {"tool", "judge", "retry", "note"} <= set(kinds_live) and all("at" in e for e in done.events)
    tools_seen = [e["summary"] for e in done.events if e["type"] == "tool"]
    assert any(s.startswith("2 recipes") for s in tools_seen)
    assert any(str(e.get("text", "")).startswith("Kept 2") for e in done.events if e["type"] == "note")
    assert any("kiwi slices (allergy:kiwi)" in s for s in tools_seen)
    assert [e["score"] for e in done.events if e["type"] == "judge"] == [3, 5]
    assert all("model" in s and "seconds" in s for s in final["steps"])

    stream = await client.get(f"/api/runs/{run_id}/events", headers=cookie())
    kinds = [json.loads(l[6:])["type"] for l in stream.text.splitlines() if l.startswith("data: ")]
    assert kinds[-1] == "final" and "review" in kinds

    assert (await client.get(f"/api/runs/{run_id}", headers=cookie("someone-else"))).status_code == 404
    detail = (await client.get(f"/api/runs/{run_id}", headers=cookie())).json()
    assert detail["status"] == "done" and detail["final_output"] == "Final plan text."
    assert (await client.get(f"/api/runs/{run_id}/calendar.ics", headers=cookie())).text.startswith("BEGIN:VCALENDAR")

    recipe_id = final["recipes"][0]["id"]
    assert (await client.post(f"/api/runs/{run_id}/feedback", headers=h,
                              json={"recipe_id": recipe_id, "label": "like", "note": "could be spicier"})).status_code == 200
    assert (await client.post(f"/api/runs/{run_id}/feedback", headers=h,
                              json={"recipe_id": "999", "label": "like"})).status_code == 404

    lessons = (await client.get("/api/admin/lessons", headers=cookie("admin-1"))).json()
    assert len(lessons) == 1 and lessons[0]["text"] == "Final plan text."

    await asyncio.sleep(0.2)  # background jury
    ev = (await client.get("/api/evals")).json()
    assert ev["runs_judged"] == 1 and ev["avg_jury"] == 4 and ev["first_try_safety_pass_rate"] == 0.0

    constraints = (await client.get("/api/me/constraints", headers=cookie())).json()
    assert {"name": "kiwi", "keywords": "kiwi, kiwifruit, chinese gooseberry"} in constraints["allergies"]

    r = await client.post(f"/api/runs/{run_id}/rerun", headers=h,
                          json={"task_id": 3, "description": "Grocery list for 4 servings"})
    assert r.status_code == 200
    done = await wait_for(rm, run_id, "done")
    final2 = next(e for e in done.events if e["type"] == "final")
    assert [s["task_id"] for s in final2["steps"]] == [1, 2, 3, 4]
    assert final2["safety_scores"] == [3, 5]  # safety step was before the rerun point, so it was kept
    assert final2["plan"]["tasks"][2]["description"] == "Grocery list for 4 servings"

    # daily cap is 3 in tests: start + rerun used 2
    third = (await client.post("/api/runs", data={"goal": "one more"}, headers=h)).json()["run_id"]
    await wait_for(rm, third, "review")
    assert (await client.post(f"/api/runs/{third}/stop", headers=h)).status_code == 200
    assert (await client.post("/api/runs", data={"goal": "over the cap"}, headers=h)).status_code == 429

    assert (await client.delete("/api/me", headers=h)).status_code == 200
    assert (await client.get("/api/runs", headers=cookie())).json() == []
    assert (await client.get("/api/me/constraints", headers=cookie())).json() == {"allergies": [], "avoid": []}


async def test_edit_future_step_and_stop(client):
    rm = app.state.runs
    h = {**cookie("u2"), **ORIGIN}
    run_id = (await client.post("/api/runs", data={"goal": "chicken rice"}, headers=h)).json()["run_id"]
    await wait_for(rm, run_id, "review")
    assert (await client.patch(f"/api/runs/{run_id}/plan", headers=h,
                               json={"task_id": 3, "description": "x"})).status_code == 409  # not running yet
    await client.post(f"/api/runs/{run_id}/approve", headers=h, json={})
    # edit step 4 while the run goes; it applies when step 4 starts
    from app.graph import control
    assert control.request_edit(run_id, 4, "Schedule dinner Tuesday 19:00")
    done = await wait_for(rm, run_id, "done")
    final = next(e for e in done.events if e["type"] == "final")
    assert final["plan"]["tasks"][3]["description"] == "Schedule dinner Tuesday 19:00"
    assert run_id not in control.edits  # registry is cleared after the run


async def test_guest_trials_then_sign_in_keeps_runs(client, monkeypatch):
    rm = app.state.runs
    assert (await client.get("/api/trial")).json() == {"trials_left": 2}
    r = await client.post("/api/auth/guest", headers=ORIGIN)
    h = {"cookie": f"{auth.COOKIE}={r.cookies[auth.COOKIE]}", **ORIGIN}
    assert (await client.get("/api/me", headers=h)).json()["guest"] is True

    run_ids = []
    for left in (1, 0):
        run_id = (await client.post("/api/runs", data={"goal": "chicken rice"}, headers=h)).json()["run_id"]
        run_ids.append(run_id)
        assert (await client.get("/api/trial", headers=h)).json() == {"trials_left": left}
        await wait_for(rm, run_id, "review")
        await client.post(f"/api/runs/{run_id}/stop", headers=h)
        await wait_for(rm, run_id, "stopped")
    third = await client.post("/api/runs", data={"goal": "chicken rice"}, headers=h)
    assert third.status_code == 429 and "Sign in" in third.json()["detail"]

    # Saving to an account needs sign-in.
    assert (await client.get("/api/me/constraints", headers=h)).status_code == 403
    assert (await client.post(f"/api/runs/{run_ids[0]}/feedback", headers=h,
                              json={"recipe_id": "1", "label": "like"})).status_code == 403

    # Another visitor (a fresh browser) is stopped by the shared daily guest cap.
    client.cookies.clear()
    other = await client.post("/api/auth/guest", headers=ORIGIN)
    h2 = {"cookie": f"{auth.COOKIE}={other.cookies[auth.COOKIE]}", **ORIGIN}
    assert "Today's free runs" in (await client.post("/api/runs", data={"goal": "x"}, headers=h2)).json()["detail"]

    # Signing in moves the trial runs into the account.
    async def fake_verify(_):
        return {"uid": "g-123", "name": "Shwetha"}
    monkeypatch.setattr("app.main.verify_google", fake_verify)
    client.cookies.clear()
    login = await client.post("/api/auth/google", headers=h, json={"credential": "x"})
    member = {"cookie": f"{auth.COOKIE}={login.cookies[auth.COOKIE]}", **ORIGIN}
    assert sorted(r["run_id"] for r in (await client.get("/api/runs", headers=member)).json()) == sorted(run_ids)
    assert (await client.get("/api/runs", headers=h)).json() == []
    assert (await client.get("/api/trial", headers=member)).json() == {"trials_left": 0}


async def test_fallback_when_primary_is_rate_limited():
    from langchain.agents import create_agent
    from langchain.agents.middleware import ModelFallbackMiddleware
    from conftest import FakeAgentModel

    class RateLimited(FakeAgentModel):
        def _generate(self, *a, **k):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    agent = create_agent(model=RateLimited(), tools=[], middleware=[ModelFallbackMiddleware(FakeAgentModel())])
    out = await agent.ainvoke({"messages": [{"role": "user", "content": "hi"}]})
    assert out["messages"][-1].text.startswith("Done.")


async def test_run_agent_reports_rate_limit_switch():
    from langchain.agents import create_agent
    from langchain.agents.middleware import ModelFallbackMiddleware
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from conftest import FakeAgentModel
    from app.graph import _run_agent

    class RateLimited(FakeAgentModel):
        def _generate(self, *a, **k):
            raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")

    class Lite(FakeAgentModel):
        def _generate(self, *a, **k):
            msg = AIMessage(content="ok", response_metadata={"model_name": "gemini-3.5-flash-lite"})
            return ChatResult(generations=[ChatGeneration(message=msg)])

    agent = create_agent(model=RateLimited(), tools=[], middleware=[ModelFallbackMiddleware(Lite())])
    assert await _run_agent(agent, "hi") == ("ok", "gemini-3.5-flash-lite", "rate limit")
