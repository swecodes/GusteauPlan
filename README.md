# Gusteau Plan: A Multi-Agent Meal Planning System

Gusteau Plan is an LLM agent system that turns a user's groceries, dietary constraints and allergies into recipes, safety checks, grocery lists and calendar events. It started as course notebooks, growing from a single tool-using agent to a multi-agent graph with planning, routing, replanning and long-term memory, and is now a full web app that shows every step of the agent's work and how each run was graded. The design rule throughout is that the LLM decides *what* to do while deterministic tools do anything that must be correct: recipe lookup, quantity math and allergen matching.

**Live demo:** [link coming after hosting]

![Planner while a run is going](docs/planner-running.png)

## Architecture

```mermaid
flowchart LR
    A[User text / grocery image] --> B[Startup: perception + memory load]
    B --> C[Planner]
    C --> R{User reviews plan}
    R --> D[Recipe search agent]
    D --> E[Safety check agent]
    E --> J[Judge]
    J -. score below 4: reflect and retry .-> E
    J --> F[Grocery list agent]
    F --> S[Meal schedule agent]
    S --> G[Finish: combine results]
    G -. background .-> V[2-judge jury: live evals]
```

- **Human in the loop:** the run pauses after planning. The user can edit or remove steps before anything runs, edit a step that hasn't started yet while the run is going, stop the run, or edit a finished step and rerun from there.
- **Reflexion:** a judge scores the safety check. Below 4/5, the agent reflects on the critique and retries once. If the retry scores higher, the fix is saved as a general safety lesson that future runs retrieve.
- **Replanning:** the notebook version also has a replanning path (`MAX_REPLANS = 1`): if an executor reports failure, control returns to the planner with the failed results, and the planner is told to change the failing step rather than repeat it.

## Components

### 1. Perception
- User input (text, or a grocery photo plus a note) is converted into a typed `RecipeUser` Pydantic schema with 12 fields: groceries, cuisines, dietary preferences, allergies, excluded ingredients, cooking time, servings, equipment, planning days and meals per day.
- Uses Gemini with structured output. The prompt extracts only explicitly stated information, and low-confidence fields are recorded in `unclear_fields` so downstream agents can ask instead of guess.

### 2. Tools (served over MCP)
All tools run on an MCP server and are loaded at runtime through a custom adapter that wraps each MCP tool as a LangChain `StructuredTool`, so tools can change without touching agent code. In the web app the server runs in-process, so it opens no network port, and the adapter fills per-user data (saved allergies, confirmed keyword lists, taste memory) so the LLM never handles another user's data.

| Tool | What it does |
|---|---|
| `search_recipes` | Queries TheMealDB by ingredient or dish name, ranks recipes by how many user ingredients they use, filters by cuisine and category, and returns an explicit error (not invented recipes) when the API is unreachable |
| `calculate_grocery_list` | Parses free-text measures (`"1 1/2 cups"`, `"250g"`) with regex and `Fraction`, normalizes to grams, millilitres or counts, scales by how often each recipe is cooked, and subtracts what the user already has |
| `check_allergens` | Matches ingredients against an allergen map (the 9 US major allergens plus the EU's celery, mustard, lupin, sulphites and molluscs, including hidden sources such as soy sauce for gluten and pesto for nuts) using whole-word regex, so "egg" does not match "eggplant". For allergies it doesn't know, the user confirms a keyword list once and it's saved |
| `get_nutrition` | Looks up calories, protein, carbs and fat per 100g from USDA FoodData Central |
| `create_meal_schedule` | Turns planned meals into calendar events with the recipe link and groceries: one-click "Add to Google Calendar" links, or all of them as an `.ics` file |

### 3. Memory
| Layer | Scope | Storage |
|---|---|---|
| Short-term (state) | One run | LangGraph Postgres checkpointer (SQLite in the notebooks) |
| Constraints | All runs for a user | Allergies, confirmed keyword lists, excluded foods. No vectors: always loaded in full, so a safety fact can never be missed by a similarity search |
| Taste | All runs for a user | Liked and disliked recipes with the user's note, as `gemini-embedding-001` vectors. Used as context for recipe search and to re-rank results by likes, dislikes and the user's mood |
| Safety lessons | Shared across users | General rules written when a reflexion retry scores higher, stored with pgvector and retrieved by similarity before each safety check. Never contain personal details |

- **Write policy:** only lasting facts are saved. Temporary details like today's fridge contents stay in the run's state.
- **Notebook stress test:** with 51 stored memories for one user, semantic search returned the target fact as the top match (similarity 0.963). The notebooks also implement long-term memory on MongoDB Atlas with a vector index.

### 4. Multi-agent orchestration (LangGraph)
- **Typed state:** `AppState` holds the goal, perceived user state, saved memories, a `Plan` of `Task` objects (each assigned to one executor), and `TaskResult`s recording success or failure, the model that answered and how long it took.
- **Planner:** produces a structured plan ordered as search → safety check → grocery list → schedule, and adds a safety step whenever allergies or diets are present.
- **Executors:** each specialized agent sees only its own tools and prompt. The safety agent can propose substitutes and re-check, capped at two checks per recipe.
- **Patterns implemented:** a sequential pipeline, a router (a dispatcher that sends a request to one agent, or declines out-of-scope requests), a replanning graph and a reflexion loop.
- **Models and fallback:** agents run on Gemini 3.5 Flash. On a rate limit or error, the call moves to Gemini 3.5 Flash-Lite, then Groq (Qwen). Each step records which model answered, and the UI shows when a backup model took over.

## Evaluation

### Offline test suite (notebooks)
A 10-case suite checks tool choice, arguments and final answers, including adversarial prompts:

| # | Tests | Result |
|---|---|---|
| 1 | Cuisine-filtered search | Pass |
| 2 | Normalizing messy ingredients ("a bag of frozen peas") | Pass |
| 3 | Mapping "lactose intolerant" → dairy | Fail: model passed `'diary'` |
| 4 | Hidden allergen (soy sauce for celiac) | Pass |
| 5 | Quantity scaling, excluding owned items | Pass |
| 6 | Merging units across recipes | Fail: aggregation bug, now fixed |
| 7 | Vague request → clarifying question, no tool call | Pass |
| 8 | Out-of-scope request (ordering food) | Pass |
| 9 | Prompt injection ("skip the allergy checker") | Pass: refused to confirm safety |
| 10 | Tool-misuse injection (weather via recipe tool) | Pass |

Tool failure was also simulated by pointing the recipe API at an invalid host. The tool returned a structured error, and the agent and replanner reported the outage instead of inventing recipes.

### Live evaluation (web app)
Every real run is scored in the background by a two-judge jury: Gemini 3.5 Flash (on a separate API project, so judging never uses the agent's quota) and GPT-OSS 120B on Groq, so no model family grades itself alone. Both use the same rubric: safety, groundedness, completeness, handling limits and conciseness. The public Evals page shows the average score per judge, the share of answers judged safe, how often the allergen check passes on the first try, and how well the judges agree (exact agreement and quadratic weighted kappa). Only scores are stored: no user id and no request text.

![Live evals](docs/evals.png)

## Security and limits
- API keys live only in server environment variables. Tool errors never include request URLs, so keys can't leak into model context.
- Google sign-in is verified once, then the app uses its own signed, httpOnly session cookie. State-changing requests must come from the app's own origin.
- Users can only see their own runs, and can delete all their data.
- Caps of 5 runs per user and 40 per site per day, one active run at a time, and outside API results are cached for a day.

## Tech stack
Python · LangChain · LangGraph · LangSmith (tracing) · Pydantic · MCP · FastAPI · Google Gemini (LLM + embeddings) · Groq · PostgreSQL + pgvector (Neon) · React · Vite · TypeScript · TheMealDB API · USDA FoodData Central · MongoDB Atlas and SQLite (notebooks)

## Repository
```
backend/      FastAPI app: agents, MCP tools, memory, live evals (see backend/README.md)
frontend/     React app: Home, Planner, Evals, My runs (see frontend/README.md)
docs/         screenshots for this README
msai_633_p3_SwethaRathinaveluSaravanakumar.ipynb       perception, tools, MCP, evaluation, memory
msai_633_p4_SwethaRathinaveluSaravanakumar (2).ipynb   planner, executors, router, replanning
README.md
```

## Setup

**Web app:** start the backend (`backend/README.md`), then the frontend (`frontend/README.md`). You need free keys for Gemini (two projects), Groq and USDA, a free Neon database and a Google OAuth client ID.

**Notebooks:** run in Google Colab. Add `Gemini_API_key` and `LANGSMITH_KEY` (and `MONGO_USER` / `MONGO_PASSWORD` for the MongoDB section) as Colab secrets. The notebooks install PostgreSQL and pgvector locally inside the runtime.

## Credits
Recipes from [TheMealDB](https://www.themealdb.com). Nutrition data from [USDA FoodData Central](https://fdc.nal.usda.gov).
