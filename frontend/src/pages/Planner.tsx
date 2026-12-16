import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, clock, post, type CalendarEvent, type Recipe, type Task } from "../api";
import { SignInButton, useAuth } from "../auth";
import Ticket from "../components/Ticket";
import { buildTickets, logLine, STATION, type Ticket as TicketData } from "../tickets";
import { useRun, type Review } from "../useRun";
import "./Planner.css";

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

  const tickets = useMemo(
    () => buildTickets(run.events, tasks, run.result, run.status === "review"),
    [run.events, tasks, run.result, run.status],
  );

  // Keep the ticket that's cooking in view as the rail grows.
  const pass = useRef<HTMLElement>(null);
  useEffect(() => {
    const active = pass.current?.querySelector(".is-cooking, .is-needs-you");
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    active?.scrollIntoView({ block: "nearest", inline: "center", behavior: still ? "auto" : "smooth" });
  }, [tickets]);

  const startNew = () => {
    run.reset();
    setTasks([]);
    setParams({});
  };

  return (
    <div className="page planner">
      <h1 className="planner-title">Week too packed to plan meals? Hand it over :)</h1>

      {run.status === "idle" ? (
        <RequestForm
          signedIn={!!me}
          onStarted={(id, goal) => {
            run.started(id, goal);
            setParams({ run: id });
          }}
        />
      ) : (
        <section className="order-bar" aria-label="Your request">
          <p className="order-text">“{run.goal}”</p>
          <div className="order-actions">
            {live ? (
              <button type="button" className="btn btn-secondary" onClick={() => post(`/runs/${run.runId}/stop`).catch(() => {})}>
                Stop run
              </button>
            ) : (
              <button type="button" className="btn btn-primary" onClick={startNew}>
                Start a new plan
              </button>
            )}
          </div>
        </section>
      )}

      {run.message && <p className="run-message" role="status">{run.message}</p>}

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

      {run.status !== "idle" && (
        <section className="pass" aria-label="Run progress" ref={pass}>
          <div className="pass-track">
          <div className="rail" />
          <ol className="ticket-row">
            {tickets.map((t, i) => (
              <Ticket key={t.key} ticket={t} number={i + 1}>
                {run.runId && (
                  <TicketActions
                    ticket={t}
                    runId={run.runId}
                    status={run.status}
                    onEdited={(id, text) => setTasks((all) => all.map((x) => (x.id === id ? { ...x, description: text } : x)))}
                    onRerun={() => {
                      run.setStatus("running");
                      run.listen(run.runId!);
                    }}
                  />
                )}
              </Ticket>
            ))}
          </ol>
          </div>
        </section>
      )}

      {run.result && run.runId && <Results runId={run.runId} result={run.result} />}

      {run.events.length > 0 && <KitchenLog events={run.events} />}
    </div>
  );
}

function RequestForm({ signedIn, onStarted }: { signedIn: boolean; onStarted: (id: string, goal: string) => void }) {
  const [goal, setGoal] = useState("");
  const [mood, setMood] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!goal.trim()) {
      setError("Tell the kitchen what you have and what you need first.");
      return;
    }
    const body = new FormData();
    body.append("goal", goal.trim());
    body.append("mood", mood.trim());
    if (photo) body.append("image", photo);
    setSending(true);
    try {
      const { run_id } = await api<{ run_id: string }>("/runs", { method: "POST", body });
      onStarted(run_id, goal.trim());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't start the run.");
    } finally {
      setSending(false);
    }
  };

  return (
    <form className="order paper on-paper" onSubmit={submit} noValidate>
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
        {signedIn ? (
          <button type="submit" className="btn btn-primary" disabled={sending}>
            {sending ? "Sending" : "Plan my meals"}
          </button>
        ) : (
          <div className="order-signin">
            <span>Sign in to plan.</span>
            <SignInButton />
          </div>
        )}
      </div>
      {error && <p className="error-text" role="alert">{error}</p>}
    </form>
  );
}

function ReviewPanel({ runId, review, onApproved }: { runId: string; review: Review; onApproved: (tasks: Task[]) => void }) {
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
    <section className="review paper on-paper" aria-labelledby="review-title">
      <h2 id="review-title">Check the plan before the kitchen starts</h2>
      <ol className="review-steps">
        {tasks.map((t, i) => (
          <li key={t.id}>
            <span className="review-station">{STATION[t.executor]}</span>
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
          <p className="review-hint">These are saved, and every future plan checks recipes for them.</p>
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

function TicketActions({
  ticket,
  runId,
  status,
  onEdited,
  onRerun,
}: {
  ticket: TicketData;
  runId: string;
  status: string;
  onEdited: (taskId: number, text: string) => void;
  onRerun: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(ticket.title);
  const [error, setError] = useState("");
  if (ticket.taskId === undefined) return null;

  const canEditAhead = status === "running" && ticket.status === "waiting";
  const canRerun = ["done", "stopped", "error"].includes(status) && (ticket.status === "done" || ticket.status === "failed");
  if (!canEditAhead && !canRerun) return null;

  const save = async () => {
    try {
      if (canEditAhead) {
        await api(`/runs/${runId}/plan`, { method: "PATCH", body: JSON.stringify({ task_id: ticket.taskId, description: text.trim() }) });
        onEdited(ticket.taskId!, text.trim());
      } else {
        await post(`/runs/${runId}/rerun`, { task_id: ticket.taskId, description: text.trim() });
        onRerun();
      }
      setEditing(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That didn't work.");
    }
  };

  if (!editing) {
    return (
      <button type="button" className="ticket-action" onClick={() => setEditing(true)}>
        {canEditAhead ? "Edit this step" : "Edit and rerun from here"}
      </button>
    );
  }
  return (
    <div className="ticket-edit">
      <label className="field">
        <span className="visually-hidden">New text for step {ticket.taskId}</span>
        <textarea rows={3} maxLength={300} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div className="ticket-edit-actions">
        <button type="button" className="ticket-action" onClick={save} disabled={!text.trim()}>
          {canEditAhead ? "Save" : "Rerun"}
        </button>
        <button type="button" className="ticket-action" onClick={() => setEditing(false)}>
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
      {result.final_output && <div className="answer paper torn">{result.final_output}</div>}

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
  const [label, setLabel] = useState<"like" | "dislike" | null>(null);
  const [note, setNote] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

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
      {recipe.image && <img src={recipe.image} alt="" loading="lazy" onError={(e) => (e.currentTarget.style.display = "none")} />}
      <div className="recipe-body">
        <h4>{recipe.name}</h4>
        <p className="recipe-meta">{[recipe.cuisine, recipe.category].filter(Boolean).join(", ")}</p>
        <a href={recipe.source} target="_blank" rel="noopener noreferrer">
          View recipe
        </a>
        {saved ? (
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

function KitchenLog({ events }: { events: ReturnType<typeof useRun>["events"] }) {
  const lines = events.map((e) => ({ at: e.at, text: logLine(e) })).filter((l) => l.text);
  return (
    <details className="log">
      <summary>Kitchen log</summary>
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
