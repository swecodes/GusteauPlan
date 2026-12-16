# Gusteau Plan: frontend

React + Vite + TypeScript, plain CSS. Fonts are bundled with the app (no Google Fonts requests).

## Run it locally

Needs Node 20.19+ or 22.12+ (`node -v`). Start the backend first (see `../backend/README.md`), then:

```bash
cd frontend
npm install
cp .env.example .env.local      # put your Google OAuth client id in it
npm run dev
```

Open http://localhost:5173. Every `/api` request is forwarded to the backend on port 8000, so the
browser sees one site and the login cookie works.

Check that `backend/.env` has `ALLOWED_ORIGINS=http://localhost:5173` and that `http://localhost:5173` is
an authorized JavaScript origin on your Google OAuth client.

## Pages

- `/`: what it does and how the kitchen works
- `/planner`: plan, approve, watch the tickets, edit a step, stop, rerun, give feedback
- `/evals`: public jury scores
- `/runs`: your past runs, the allergies you're always checked for, delete your data (and saved lessons, for the admin)

## Build

```bash
npm run build     # type-checks, then writes dist/
```

## Where the look lives

`src/styles/base.css` holds every colour, font, shadow and the paper and rail textures as CSS variables.
Each page has its own CSS file next to it.
