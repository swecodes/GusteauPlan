import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, clock, post, prettyModel, type CalendarEvent, type Recipe, type Task } from "../api";
import { SignInButton, useAuth } from "../auth";
import Dial from "../components/Dial";
import { buildSteps, logLine, mealCells, STEP_NAME, type Step } from "../steps";
import { useRun, type Review } from "../useRun";
import "./Planner.css";

const STATUS_TEXT = {
  waiting: "Waiting",
  active: "Working",
  done: "Done",
  failed: "Didn't finish",
  "needs-you": "Needs your OK",
} as const;

export default function Planner() {
  const { me } = useAuth();
  const run = useRun();
  const [params, setParams] = useSearchParams();
  const [tasks, setTasks] = useState<Task[]>([]);
  const live = run.status === "planning" || run.status === "review" || run.status === "running";

  // Open a run from the URL (from My runs, or after a reload).
  const urlRun = params.get("run");
  useEffect(() => {
    if (me && urlRun && urlRun !== run.runId) run.open(urlRun);
  }, [me, urlRun]);

  useEffect(() => {
    if (run.review && run.status === "review") setTasks(run.review.plan.tasks);
  }, [run.review, run.status]);
  useEffect(() => {
    if (run.result?.plan) setTasks(run.result.plan.tasks);
  }, [run.result]);

  const steps = useMemo(
    () => buildSteps(run.events, tasks, run.result, run.status === "review"),
    [run.events, tasks, run.result, run.status],
  );
  const cells = useMemo(() => mealCells(run.result?.calendar_events ?? []), [run.result]);

  // Keep the step that's working in view as the list grows.
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    const active = list.current?.querySelector(".is-active, .is-needs-you");
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    active?.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
  }, [steps]);

  const startNew = () => {
    run.reset();
    setTasks([]);
    setParams({});
  };

  if (run.status === "idle") {
    return (
      <div className="page planner">
        <h1 className="planner-title">Week too packed to plan meals? Hand it over :)</h1>
        <div className="planner-start">
          <RequestForm
            onStarted={(id, goal) => {
              run.started(id, goal);
              setParams({ run: id });
            }}
          />
          <Dial cells={{}} center={["Your", "week"]} caption="Your meals fill the plate as the plan comes together." />
        </div>
      </div>
    );
  }

  const done = steps.filter((s) => s.status === "done").length;
  const current = steps.find((s) => s.status === "active" || s.status === "needs-you");
  const meals = Object.keys(cells).length;
  const center: [string, string] = run.result
    ? meals > 0
      ? [String(meals), meals === 1 ? "meal planned" : "meals planned"]
      : ["Done", "no meals booked"]
    : [`${done}/${steps.length}`, "steps done"];
  const caption = run.result
    ? meals > 0
      ? "Point at a meal to see it."
      : "This plan didn't book any meals."
    : current
      ? current.status === "needs-you"
        ? "Waiting for your OK on the plan."
        : `Now: ${current.name.toLowerCase()}`
      : "Starting up";

  return (
    <div className="page planner">
      <section className="order-bar" aria-label="Your request">
        <p className="order-text">{run.goal}</p>
        {live ? (
          <button type="button" className="btn btn-secondary" onClick={() => post(`/runs/${run.runId}/stop`).catch(() => {})}>
            Stop run
          </button>
        ) : (
          <button type="button" className="btn btn-primary" onClick={startNew}>
            Start a new plan
          </button>
        )}
      </section>

      {run.message && (
        <p className="run-message" role="status">
          {run.message}
        </p>
      )}

      <div className="workspace">
        <div className="workspace-dial">
          <Dial cells={cells} track={steps.map(({ key, name, status }) => ({ key, label: name, status }))} center={center} caption={caption} />
        </div>

        <div className="workspace-steps">
          {run.status === "review" && run.review && run.runId && (
            <ReviewPanel
              runId={run.runId}
              review={run.review}
              onApproved={(approved) => {
                setTasks(approved);
                run.setStatus("running");
              }}
            />
          )}

          <ol className="steps" ref={list} aria-label="Run progress">
            {steps.map((step) => (
              <li key={step.key} className={`step is-${step.status}`}>
                <span className="step-mark" aria-hidden="true" />
                <div className="step-body">
                  <div className="step-head">
                    <h2>{step.name}</h2>
                    <span className="step-status">{STATUS_TEXT[step.status]}</span>
                  </div>
                  <p className="step-title">{step.title}</p>
                  {step.lines.length > 0 && (
                    <ul className="step-lines">
                      {step.lines.map((line, i) => (
                        <li key={i}>{line}</li>
                      ))}
                    </ul>
                  )}
                  {(step.model || step.seconds) && (
                    <p className="step-meta">
                      {[prettyModel(step.model ?? ""), step.seconds ? `${step.seconds}s` : ""].filter(Boolean).join(", ")}
                    </p>
                  )}
                  {step.switchReason && <p className="step-switch">A backup model took over after a {step.switchReason}.</p>}
                  {step.output && (
                    <details className="step-output">
                      <summary>Read what this step wrote</summary>
                      <p>{step.output}</p>
                    </details>
                  )}
                  {run.runId && (
                    <StepActions
                      step={step}
                      runId={run.runId}
                      status={run.status}
                      onEdited={(id, text) => setTasks((all) => all.map((x) => (x.id === id ? { ...x, description: text } : x)))}
                      onRerun={() => {
                        run.setStatus("running");
                        run.listen(run.runId!);
                      }}
                    />
                  )}
                </div>
              </li>
            ))}
          </ol>
        </div>
      </div>

      {run.result && run.runId && <Results runId={run.runId} result={run.result} />}

      {run.events.length > 0 && <ActivityLog events={run.events} />}
    </div>
  );
}

function RequestForm({ onStarted }: { onStarted: (id: string, goal: string) => void }) {
  const { me, member, trialsLeft, refresh } = useAuth();
  const [showSignIn, setShowSignIn] = useState(false);
  const [goal, setGoal] = useState("");
  const [mood, setMood] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!goal.trim()) {
      setError("Say what you have and what you need first.");
      return;
    }
    const body = new FormData();
    body.append("goal", goal.trim());
    body.append("mood", mood.trim());
    if (photo) body.append("image", photo);
    setSending(true);
    try {
      if (!me) await post("/auth/guest"); // first free run: start a guest session
      const { run_id } = await api<{ run_id: string }>("/runs", { method: "POST", body });
      await refresh();
      onStarted(run_id, goal.trim());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't start the run.");
    } finally {
      setSending(false);
    }
  };

  return (
    <form className="order panel" onSubmit={submit} noValidate>
      <label className="field order-goal">
        Your request
        <textarea
          rows={3}
          maxLength={1000}
          value={goal}
          onChange={(e) => {
            setGoal(e.target.value);
            setError("");
          }}
          placeholder="I have chicken, rice and spinach. Lunches Monday to Friday at 1pm. No peanuts."
        />
      </label>
      <label className="field">
        In the mood for (optional)
        <input type="text" maxLength={100} value={mood} onChange={(e) => setMood(e.target.value)} placeholder="Something spicy" />
      </label>
      <div className="order-row">
        <label className="btn btn-secondary photo-picker">
          {photo ? `Photo: ${photo.name}` : "Add a grocery photo"}
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="visually-hidden"
            onChange={(e) => {
              const file = e.target.files?.[0] ?? null;
              if (file && file.size > 5 * 1024 * 1024) {
                setError("Photos must be under 5 MB.");
                return;
              }
              setPhoto(file);
            }}
          />
        </label>
        {photo && (
          <button type="button" className="btn btn-secondary" onClick={() => setPhoto(null)}>
            Remove photo
          </button>
        )}
        <span className="order-spacer" />
        {member ? (
          <button type="submit" className="btn btn-primary" disabled={sending}>
            {sending ? "Sending" : "Plan my meals"}
          </button>
        ) : trialsLeft ? (
          <>
            <button type="submit" className="btn btn-primary" disabled={sending}>
              {sending ? "Sending" : `Try it free, ${trialsLeft} ${trialsLeft === 1 ? "run" : "runs"} left`}
            </button>
            <button type="button" className="link-btn" onClick={() => setShowSignIn((v) => !v)}>
              or sign in
            </button>
          </>
        ) : trialsLeft === 0 ? (
          <span className="order-signin">You've used your free runs. Sign in to plan more.</span>
        ) : null}
      </div>
      {!member && (showSignIn || trialsLeft === 0) && <SignInButton />}
      {error && <p className="error-text" role="alert">{error}</p>}
    </form>
  );
}

function ReviewPanel({ runId, review, onApproved }: { runId: string; review: Review; onApproved: (tasks: Task[]) => void }) {
  const { member } = useAuth();
  const [tasks, setTasks] = useState(review.plan.tasks);
  const [keywords, setKeywords] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(review.keyword_proposals).map(([a, words]) => [a, words.join(", ")])),
  );
  const [error, setError] = useState("");

  const approve = async () => {
    const kept = tasks.filter((t) => t.description.trim());
    if (kept.length === 0) {
      setError("Keep at least one step.");
      return;
    }
    try {
      await post(`/runs/${runId}/approve`, {
        tasks: kept.map(({ executor, description }) => ({ executor, description: description.trim() })),
        keywords,
      });
      onApproved(kept.map((t, i) => ({ ...t, id: i + 1, description: t.description.trim() })));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't approve the plan.");
    }
  };

  return (
    <section className="review panel" aria-labelledby="review-title">
      <h2 id="review-title">Check the plan before it starts</h2>
      <ol className="review-steps">
        {tasks.map((t, i) => (
          <li key={t.id}>
            <span className="review-name">{STEP_NAME[t.executor]}</span>
            <label className="field">
              <span className="visually-hidden">Step {i + 1}</span>
              <input
                type="text"
                maxLength={300}
                value={t.description}
                onChange={(e) => setTasks(tasks.map((x) => (x.id === t.id ? { ...x, description: e.target.value } : x)))}
              />
            </label>
            <button type="button" className="btn btn-secondary" onClick={() => setTasks(tasks.filter((x) => x.id !== t.id))}>
              Remove
            </button>
          </li>
        ))}
      </ol>
      {Object.keys(keywords).length > 0 && (
        <div className="review-keywords">
          {Object.entries(keywords).map(([allergy, line]) => (
            <label key={allergy} className="field">
              Words to watch for with your {allergy} allergy
              <input type="text" value={line} onChange={(e) => setKeywords({ ...keywords, [allergy]: e.target.value })} />
            </label>
          ))}
          <p className="review-hint">
            {member ? "These are saved, and every future plan checks recipes for them." : "Used for this plan. Sign in to save them for future plans."}
          </p>
        </div>
      )}
      <div className="review-actions">
        <button type="button" className="btn btn-primary" onClick={approve}>
          Approve and start
        </button>
      </div>
      {error && <p className="error-text" role="alert">{error}</p>}
    </section>
  );
}

function StepActions({
  step,
  runId,
  status,
  onEdited,
  onRerun,
}: {
  step: Step;
  runId: string;
  status: string;
  onEdited: (taskId: number, text: string) => void;
  onRerun: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(step.title);
  const [error, setError] = useState("");
  if (step.taskId === undefined) return null;

  const canEditAhead = status === "running" && step.status === "waiting";
  const canRerun = ["done", "stopped", "error"].includes(status) && (step.status === "done" || step.status === "failed");
  if (!canEditAhead && !canRerun) return null;

  const save = async () => {
    try {
      if (canEditAhead) {
        await api(`/runs/${runId}/plan`, { method: "PATCH", body: JSON.stringify({ task_id: step.taskId, description: text.trim() }) });
        onEdited(step.taskId!, text.trim());
      } else {
        await post(`/runs/${runId}/rerun`, { task_id: step.taskId, description: text.trim() });
        onRerun();
      }
      setEditing(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That didn't work.");
    }
  };

  if (!editing) {
    return (
      <button type="button" className="link-btn" onClick={() => setEditing(true)}>
        {canEditAhead ? "Edit this step" : "Edit and rerun from here"}
      </button>
    );
  }
  return (
    <div className="step-edit">
      <label className="field">
        <span className="visually-hidden">New text for step {step.taskId}</span>
        <textarea rows={3} maxLength={300} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div className="step-edit-actions">
        <button type="button" className="link-btn" onClick={save} disabled={!text.trim()}>
          {canEditAhead ? "Save" : "Rerun"}
        </button>
        <button type="button" className="link-btn" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </div>
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}

function Results({ runId, result }: { runId: string; result: NonNullable<ReturnType<typeof useRun>["result"]> }) {
  return (
    <section className="results" aria-labelledby="results-title">
      <h2 id="results-title">Your plan</h2>
      {result.final_output && <div className="answer">{result.final_output}</div>}

      {result.recipes.length > 0 && (
        <>
          <h3 className="results-sub">Recipes</h3>
          <ul className="recipes">
            {result.recipes.map((r) => (
              <RecipeCard key={r.id} recipe={r} runId={runId} />
            ))}
          </ul>
        </>
      )}

      {result.calendar_events.length > 0 && <CalendarList runId={runId} events={result.calendar_events} />}
    </section>
  );
}

function RecipeCard({ recipe, runId }: { recipe: Recipe; runId: string }) {
  const { member } = useAuth();
  const [label, setLabel] = useState<"like" | "dislike" | null>(null);
  const [note, setNote] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [photo, setPhoto] = useState(true);

  const save = async () => {
    if (!label) {
      setError("Pick one first.");
      return;
    }
    try {
      await post(`/runs/${runId}/feedback`, { recipe_id: recipe.id, label, note: note.trim() });
      setSaved(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save that.");
    }
  };

  return (
    <li className="recipe">
      {recipe.image && photo ? (
        <img src={recipe.image} alt="" loading="lazy" onError={() => setPhoto(false)} />
      ) : (
        <span className="recipe-plate" aria-hidden="true" />
      )}
      <div className="recipe-body">
        <h4>{recipe.name}</h4>
        <p className="recipe-meta">{[recipe.cuisine, recipe.category].filter(Boolean).join(", ")}</p>
        <a href={recipe.source} target="_blank" rel="noopener noreferrer">
          View recipe
        </a>
        {!member ? (
          <p className="recipe-saved">Sign in to tell it what you liked, so future plans fit better.</p>
        ) : saved ? (
          <p className="recipe-saved">Saved. Future plans will take this into account.</p>
        ) : (
          <div className="recipe-feedback">
            <div className="recipe-choice" role="group" aria-label={`Your take on ${recipe.name}`}>
              <button type="button" className="btn btn-secondary" aria-pressed={label === "like"} onClick={() => { setLabel("like"); setError(""); }}>
                I liked it
              </button>
              <button type="button" className="btn btn-secondary" aria-pressed={label === "dislike"} onClick={() => { setLabel("dislike"); setError(""); }}>
                Not for me
              </button>
            </div>
            <label className="field">
              Note (optional)
              <input type="text" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Could be spicier" />
            </label>
            <button type="button" className="btn btn-primary" onClick={save}>
              Save feedback
            </button>
            {error && <p className="error-text">{error}</p>}
          </div>
        )}
      </div>
    </li>
  );
}

function CalendarList({ runId, events }: { runId: string; events: CalendarEvent[] }) {
  const when = (iso: string) => new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  return (
    <>
      <h3 className="results-sub">On your calendar</h3>
      <ul className="calendar">
        {events.map((e) => (
          <li key={e.start + e.title}>
            <span>
              <strong>{e.title}</strong>
              <br />
              {when(e.start)}
            </span>
            <a className="btn btn-secondary" href={e.google_calendar_url} target="_blank" rel="noopener noreferrer">
              Add to Google Calendar
            </a>
          </li>
        ))}
      </ul>
      <a className="btn btn-secondary" href={`/api/runs/${runId}/calendar.ics`}>
        Download all as a calendar file
      </a>
    </>
  );
}

function ActivityLog({ events }: { events: ReturnType<typeof useRun>["events"] }) {
  const lines = events.map((e) => ({ at: e.at, text: logLine(e) })).filter((l) => l.text);
  return (
    <details className="log">
      <summary>Activity log, with times</summary>
      <ol>
        {lines.map((l, i) => (
          <li key={i}>
            <time>{clock(l.at)}</time>
            <span>{l.text}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}
