import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Evals as EvalData } from "../api";
import "./Evals.css";

const fmt = (n: number | null, suffix = "") => (n === null ? "—" : `${n}${suffix}`);

export default function Evals() {
  const [data, setData] = useState<EvalData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<EvalData>("/evals").then(setData).catch(() => setError("Couldn't load the scores. Try again in a minute."));
  }, []);

  return (
    <div className="page evals">
      <h1>How every run is graded</h1>
      <p className="evals-lede">
        After each real run, two judges read the final answer and score it from 1 to 5 for safety, accuracy, completeness and honesty
        about what it couldn't do. One judge is a Gemini model, the other an open model on Groq, so no model family grades itself alone.
        Only the scores are kept: no names, no requests.
      </p>

      {error && <p className="error-text">{error}</p>}
      {data && data.runs_judged === 0 && (
        <div className="evals-empty panel">
          <p>No runs graded yet. Plan some meals and the first score shows up here.</p>
          <Link to="/planner" className="btn btn-primary">
            Plan my meals
          </Link>
        </div>
      )}
      {data && data.runs_judged > 0 && <Scorecard data={data} />}
    </div>
  );
}

function Scorecard({ data }: { data: EvalData }) {
  return (
    <>
      <section className="score-hero" aria-label="Average score">
        <ScoreRings gemini={data.avg_gemini} groq={data.avg_groq} jury={data.avg_jury} />
        <div>
          <p className="score-caption">
            Average of both judges across {data.runs_judged} graded {data.runs_judged === 1 ? "run" : "runs"}.
            {data.runs_judged < 30 && " With fewer than 30 runs these numbers can still swing a lot."}
          </p>
          <p className="score-key">
            <span className="key key-gemini" /> Gemini judge, outer ring <span className="key key-groq" /> Groq judge, inner ring
          </p>
        </div>
      </section>

      <dl className="stats">
        <Stat label="Gemini judge" value={fmt(data.avg_gemini, " / 5")} />
        <Stat label="Groq judge" value={fmt(data.avg_groq, " / 5")} />
        <Stat label="Judged safe by both" value={fmt(data.pct_safe, "%")} />
        <Stat label="Allergen check right on the first try" value={fmt(data.first_try_safety_pass_rate, "%")} />
        <Stat label="Judges gave the same score" value={fmt(data.exact_agreement, "%")} />
        <Stat label="Agreement beyond chance (weighted kappa)" value={fmt(data.weighted_kappa)} />
      </dl>

      <section className="charts">
        <div>
          <h2>Score spread</h2>
          <Distribution counts={data.score_counts} />
        </div>
        <div>
          <h2>Average by day</h2>
          <Trend daily={data.daily} />
        </div>
      </section>
    </>
  );
}

/** Each judge's average out of 5 as an arc, the average of both in the middle. */
function ScoreRings({ gemini, groq, jury }: { gemini: number | null; groq: number | null; jury: number | null }) {
  const ring = (r: number, value: number | null, cls: string) => {
    const length = 2 * Math.PI * r;
    const filled = value === null ? 0 : (value / 5) * length;
    return (
      <>
        <circle r={r} className="ring-track" />
        <circle r={r} className={cls} strokeDasharray={`${filled} ${length}`} transform="rotate(-90)" />
      </>
    );
  };
  return (
    <svg className="rings" viewBox="-110 -110 220 220" role="img" aria-label={`Average ${fmt(jury)} out of 5. Gemini judge ${fmt(gemini)}, Groq judge ${fmt(groq)}.`}>
      {ring(96, gemini, "ring ring-gemini")}
      {ring(78, groq, "ring ring-groq")}
      <text y="-2" className="rings-score">
        {fmt(jury)}
      </text>
      <text y="30" className="rings-out-of">
        out of 5
      </text>
    </svg>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function Distribution({ counts }: { counts: EvalData["score_counts"] }) {
  const max = Math.max(1, ...[1, 2, 3, 4, 5].flatMap((s) => [counts.gemini[s] ?? 0, counts.groq[s] ?? 0]));
  return (
    <div className="dist" role="img" aria-label="How many runs got each score, per judge">
      {[1, 2, 3, 4, 5].map((s) => (
        <div key={s} className="dist-col">
          <div className="dist-bars">
            <span className="bar bar-gemini" style={{ height: `${((counts.gemini[s] ?? 0) / max) * 100}%` }} title={`Gemini: ${counts.gemini[s] ?? 0}`} />
            <span className="bar bar-groq" style={{ height: `${((counts.groq[s] ?? 0) / max) * 100}%` }} title={`Groq: ${counts.groq[s] ?? 0}`} />
          </div>
          <span className="dist-label">{s}</span>
        </div>
      ))}
      <p className="dist-key">
        <span className="key key-gemini" /> Gemini judge <span className="key key-groq" /> Groq judge
      </p>
    </div>
  );
}

function Trend({ daily }: { daily: EvalData["daily"] }) {
  const points = daily.filter((d) => d.avg_jury !== null);
  if (points.length < 2) return <p className="trend-empty">A line appears here after two days of graded runs.</p>;
  const w = 480;
  const h = 180;
  const x = (i: number) => 24 + (i * (w - 48)) / (points.length - 1);
  const y = (v: number) => h - 20 - ((v - 1) / 4) * (h - 40);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.avg_jury!)}`).join(" ");
  return (
    <svg className="trend" viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Average jury score per day">
      {[1, 3, 5].map((v) => (
        <g key={v}>
          <line x1="24" x2={w - 24} y1={y(v)} y2={y(v)} className="trend-grid" />
          <text x="4" y={y(v) + 4} className="trend-axis">
            {v}
          </text>
        </g>
      ))}
      <path d={path} className="trend-line" />
      {points.map((p, i) => (
        <circle key={p.date} cx={x(i)} cy={y(p.avg_jury!)} r="4" className="trend-dot">
          <title>{`${p.date}: ${p.avg_jury} over ${p.runs} runs`}</title>
        </circle>
      ))}
    </svg>
  );
}
