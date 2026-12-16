import { Link } from "react-router-dom";
import "./Home.css";

const STATIONS = [
  { name: "Order in", job: "Reads your words or a photo of your groceries." },
  { name: "Head chef", job: "Breaks the job into steps and waits for your OK." },
  { name: "Pantry", job: "Finds real recipes, ranked by what you've liked before." },
  { name: "Allergy station", job: "Checks every ingredient. A judge sends it back if anything slipped." },
  { name: "Market run", job: "Adds up what you still need to buy." },
  { name: "Service", job: "Puts each meal on your calendar." },
];

export default function Home() {
  return (
    <div className="page home">
      <section className="hero">
        <div className="hero-copy">
        <h1>Week too packed to plan meals? Hand it over :)</h1>
        <p className="hero-lede">
          Tell it what's in your fridge. It finds real recipes, checks each one against your allergies, writes the grocery list and
          schedules the meals, and you can watch every step as it happens.
        </p>
        <div className="hero-actions">
          <Link to="/planner" className="btn btn-primary">
            Plan my meals
          </Link>
          <Link to="/evals" className="btn btn-secondary">
            See how runs are graded
          </Link>
        </div>
        </div>
        <figure className="hero-ticket drop-in" aria-label="An example order">
          <span className="ticket-clip" aria-hidden="true" />
          <div className="hero-ticket-paper paper torn">
            <h2>Kitchen order</h2>
            <dl>
              <dt>Have</dt>
              <dd>chicken, rice, spinach</dd>
              <dt>Allergy</dt>
              <dd>peanuts</dd>
              <dt>Need</dt>
              <dd>lunches, Mon to Fri, 1pm</dd>
              <dt>Mood</dt>
              <dd>something spicy</dd>
            </dl>
          </div>
          <span className="stamp" aria-hidden="true">Handed over</span>
        </figure>
      </section>

      <section className="kitchen" aria-labelledby="kitchen-title">
        <h2 id="kitchen-title">How the kitchen works</h2>
        <div className="kitchen-pass">
          <div className="rail" />
          <ol className="stations">
            {STATIONS.map((s, i) => (
              <li key={s.name} className="station paper torn drop-in" style={{ animationDelay: `${300 + i * 140}ms` }}>
                <span className="ticket-clip" aria-hidden="true" />
                <span className="station-no">No. {i + 1}</span>
                <h3>{s.name}</h3>
                <p>{s.job}</p>
              </li>
            ))}
          </ol>
        </div>
        <div className="kitchen-notes">
          <p>It remembers your allergies and the recipes you liked, so the next plan fits better.</p>
          <p>If a model hits its rate limit, a backup model takes over, and the ticket says so.</p>
          <p>
            Two judges grade every finished run. <Link to="/evals">The scores are public.</Link>
          </p>
        </div>
      </section>
    </div>
  );
}
