import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, type Constraints, type Lesson, type RunSummary } from "../api";
import { SignInButton, useAuth } from "../auth";
import "./Runs.css";

const STATUS: Record<string, string> = {
  planning: "Planning",
  review: "Waiting for your OK",
  running: "Running",
  done: "Done",
  stopped: "Stopped",
  error: "Didn't finish",
};

export default function Runs() {
  const { me, member, loading } = useAuth();
  if (loading) return null;
  if (!me) {
    return (
      <div className="page runs">
        <h1>My runs</h1>
        <p>Sign in to see your past plans and the allergies every plan checks for.</p>
        <SignInButton />
      </div>
    );
  }
  return (
    <div className="page runs">
      <h1>My runs</h1>
      <RunList />
      {member ? (
        <AllergyEditor />
      ) : (
        <section className="runs-keep">
          <h2>Keep these runs</h2>
          <p>Sign in to keep these plans in your account, save your allergies and plan more.</p>
          <SignInButton />
        </section>
      )}
      {me.is_admin && <Lessons />}
      <DeleteData />
    </div>
  );
}

function RunList() {
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  useEffect(() => {
    api<RunSummary[]>("/runs").then(setRuns).catch(() => setRuns([]));
  }, []);
  if (runs === null) return null;
  if (runs.length === 0) {
    return (
      <section className="runs-empty">
        <p>No runs yet.</p>
        <Link to="/planner" className="btn btn-primary">
          Plan my meals
        </Link>
      </section>
    );
  }
  return (
    <ol className="run-list">
      {runs.map((r) => (
        <li key={r.run_id}>
          <Link to={`/planner?run=${r.run_id}`} className="run-goal">
            {r.goal}
          </Link>
          <p className="run-meta">
            <span>{new Date(r.created).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>
            <span className={`run-status is-${r.status}`}>{STATUS[r.status] ?? r.status}</span>
          </p>
          {r.recipes && r.recipes.length > 0 && <p className="run-recipes">{r.recipes.join(", ")}</p>}
        </li>
      ))}
    </ol>
  );
}

function AllergyEditor() {
  const [rows, setRows] = useState<{ name: string; keywords: string }[]>([]);
  const [avoid, setAvoid] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    api<Constraints>("/me/constraints").then((c) => {
      setRows(c.allergies);
      setAvoid(c.avoid.join(", "));
    });
  }, []);

  const save = async () => {
    try {
      await api("/me/constraints", {
        method: "PUT",
        body: JSON.stringify({
          allergies: Object.fromEntries(rows.filter((r) => r.name.trim()).map((r) => [r.name.trim(), r.keywords])),
          avoid: avoid.split(",").map((s) => s.trim()).filter(Boolean),
        }),
      });
      setNote("Saved. Every plan checks for these from now on.");
    } catch (e) {
      setNote(e instanceof ApiError ? e.message : "Couldn't save.");
    }
  };

  return (
    <section className="allergies panel" aria-labelledby="allergy-title">
      <h2 id="allergy-title">Always checked for</h2>
      <p className="allergies-hint">
        Common allergies like gluten or peanuts are already known. For anything else, list the words a recipe might use for it.
      </p>
      {rows.map((r, i) => (
        <div key={i} className="allergy-row">
          <label className="field">
            Allergy
            <input type="text" maxLength={60} value={r.name} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
          </label>
          <label className="field">
            Words to watch for (optional)
            <input type="text" value={r.keywords} placeholder="Only needed for uncommon allergies" onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, keywords: e.target.value } : x)))} />
          </label>
          <button type="button" className="btn btn-secondary" onClick={() => setRows(rows.filter((_, j) => j !== i))}>
            Remove
          </button>
        </div>
      ))}
      <button type="button" className="btn btn-secondary" onClick={() => setRows([...rows, { name: "", keywords: "" }])}>
        Add an allergy
      </button>
      <label className="field">
        Foods you don't eat
        <input type="text" value={avoid} placeholder="mushrooms, olives" onChange={(e) => setAvoid(e.target.value)} />
      </label>
      <div>
        <button type="button" className="btn btn-primary" onClick={save}>
          Save
        </button>
      </div>
      {note && <p role="status">{note}</p>}
    </section>
  );
}

function Lessons() {
  const [lessons, setLessons] = useState<Lesson[]>([]);
  useEffect(() => {
    api<Lesson[]>("/admin/lessons").then(setLessons).catch(() => setLessons([]));
  }, []);
  const remove = async (id: string) => {
    await api(`/admin/lessons/${id}`, { method: "DELETE" });
    setLessons(lessons.filter((l) => l.id !== id));
  };
  return (
    <section className="lessons" aria-labelledby="lessons-title">
      <h2 id="lessons-title">Safety lessons learned from past runs</h2>
      {lessons.length === 0 ? (
        <p className="lessons-empty">None yet. A lesson is saved when a judge catches a mistake and the retry fixes it.</p>
      ) : (
        <ul>
          {lessons.map((l) => (
            <li key={l.id}>
              <span>{l.text}</span>
              <button type="button" className="btn btn-secondary" onClick={() => remove(l.id)}>
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function DeleteData() {
  const { refresh } = useAuth();
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState("");
  const remove = async () => {
    try {
      await api("/me", { method: "DELETE" });
      await refresh();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't delete your data.");
    }
  };
  return (
    <section className="danger" aria-labelledby="danger-title">
      <h2 id="danger-title">Your data</h2>
      {confirming ? (
        <>
          <p>This deletes your allergies, your recipe feedback and every run. It can't be undone.</p>
          <div className="danger-actions">
            <button type="button" className="btn btn-danger" onClick={remove}>
              Delete everything
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setConfirming(false)}>
              Keep my data
            </button>
          </div>
        </>
      ) : (
        <button type="button" className="btn btn-secondary" onClick={() => setConfirming(true)}>
          Delete my data
        </button>
      )}
      {error && <p className="error-text">{error}</p>}
    </section>
  );
}
