# Gusteau Plan: backend

FastAPI backend for the Gusteau Plan multi-agent meal planner (ported from the course notebook).

## Run it locally

Needs Python 3.11 or newer.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then fill in the values
uvicorn app.main:app --reload --port 8000
```

Check it's up: `http://localhost:8000/api/health` should return `{"ok": true}`.

Tests (no keys, no network, no LLM calls; everything is faked):

```bash
pip install pytest pytest-asyncio httpx
python -m pytest -q
```

## What you need to fill in `.env`

| Variable | Where it comes from |
|---|---|
| `GEMINI_API_KEY` | AI Studio, project 1 (the agent) |
| `GEMINI_JUDGE_API_KEY` | AI Studio, a second project (the jury), so judging never uses the agent's quota |
| `GROQ_API_KEY` | console.groq.com |
| `USDA_API_KEY` | api.data.gov signup |
| `DATABASE_URL` | Neon dashboard, the pooled connection string |
| `GOOGLE_CLIENT_ID` | Google Cloud, APIs & Services, Credentials, OAuth client (Web application). Add `http://localhost:5173` as an authorized JavaScript origin. Only the basic sign-in scopes are used, so no app verification is needed. |
| `SESSION_SECRET` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ADMIN_GOOGLE_ID` | Your Google account's id. Sign in once, open `/api/me` and copy `id` |
| `GEMINI_RPM`, `GROQ_RPM` | Just under the per-minute limits shown in your AI Studio and Groq dashboards |

Never commit `.env`. `.gitignore` already excludes it.

## Which routes make LLM calls

| Route | LLM calls | Embedding calls |
|---|---|---|
| `POST /api/runs` (start, until the plan is ready) | 2 (perceive + planner), +1 if a new allergy needs keywords; a photo is read with 1 Gemini call instead of text perception | 0 |
| `POST /api/runs/{id}/approve` (runs the steps) | about 8 to 18: recipe 2-3, safety 3-5 (+4-6 if retried, +1 lesson), grocery 2, schedule 0-2, finish 1 | 0 to 3 |
| `POST /api/runs/{id}/rerun` | the steps from the edited one onward | 0 to 3 |
| after every finished run, in the background | 2 (jury: Gemini on key 2 + Groq) | 0 |
| `POST /api/runs/{id}/feedback` | 0 | 1 |
| everything else | 0 | 0 |

Fallback for every agent call: `AGENT_MODEL`, then `AGENT_FALLBACK_MODEL`, then `GROQ_FALLBACK_MODEL`. Photos use only the two Gemini models.

## Routes

All under `/api`. Everything except `health`, `auth/google`, and `evals` needs the session cookie.

- `POST /auth/google` `{credential}`: Google ID token from the sign-in button. Sets the session cookie.
- `POST /auth/logout`, `GET /me`
- `POST /runs` (form: `goal`, optional `mood`, optional `image`) returns `{run_id}`
- `GET /runs/{id}/events`: live updates (SSE): `step_started`, `step_done` (with the model used, time taken, and why a backup model took over), `tool`, `judge`, `retry`, `note`, `review`, `final`, `stopped`, `error`. Every event has an `at` timestamp.
- `POST /runs/{id}/approve` `{tasks: [{executor, description}], keywords: {allergy: "a, b, c"}}`
- `PATCH /runs/{id}/plan` `{task_id, description}`: edit a step that hasn't started yet
- `POST /runs/{id}/stop`
- `POST /runs/{id}/rerun` `{task_id, description}`: edit a finished step and run again from there
- `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/calendar.ics`
- `POST /runs/{id}/feedback` `{recipe_id, label: like|dislike, note}`
- `GET /me/constraints`, `PUT /me/constraints`, `DELETE /me` (deletes the user's memory, taste, runs and checkpoints)
- `GET /evals`: public, aggregate online-eval numbers only
- `GET /admin/lessons`, `DELETE /admin/lessons/{id}`: only for `ADMIN_GOOGLE_ID`

## Security choices

- Keys live only in environment variables. Tool errors never include request URLs, so the USDA key can't leak into LLM context or answers.
- Login: Google's token is verified once and discarded. The session is a signed cookie: httpOnly, Secure, SameSite=Lax, path `/api`, 7 days.
- CSRF: every POST, PUT, PATCH and DELETE must come from an origin in `ALLOWED_ORIGINS`.
- No CORS headers at all. The frontend reaches the API through its own `/api` proxy, both locally (Vite proxy) and in production (host rewrite).
- Users can only see their own runs. The LLM never gets a user id, and per-user data (allergies, keyword lists, taste) is injected by the backend, not passed by the LLM.
- Saved allergies and exclusions are always applied by `check_allergens`, even if the LLM forgets to pass them.
- Outside hosts called: TheMealDB, USDA, Google (sign-in certs, Gemini), Groq. Nothing else. Recipe links that aren't plain http(s) are replaced with TheMealDB's own page.
- Uploads: max 5 MB, real file type checked (JPG/PNG/WEBP), kept in memory only, never stored.
- Caps: 5 runs per user per day, 40 per site per day, one active run per user. Outside API results are cached for a day, and each tool call does at most 8 lookups.
- Checkpoints can only load this app's own state classes.
- API docs pages (`/docs`) are turned off. Server errors return a generic message; details stay in the logs.
- The MCP tool server runs in-process, so it opens no network port.
- Online eval stores only scores: no user id, no request text.
