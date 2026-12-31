import { Link } from "react-router-dom";
import Dial from "../components/Dial";
import "./Home.css";

// The example order, drawn on the plate: lunches Monday to Friday.
const EXAMPLE = {
  "0-1": "Chicken and spinach rice",
  "1-1": "Spicy chicken wrap",
  "2-1": "Spinach dal with rice",
  "3-1": "Chicken fried rice",
  "4-1": "Chilli chicken bowl",
};

const STEPS = [
  { name: "Reads your request", job: "Your words, or a photo of your groceries." },
  { name: "Plans the steps", job: "Breaks the job down and shows you the plan." },
  { name: "Waits for your OK", job: "Change or remove any step before it starts." },
  { name: "Finds recipes", job: "Real recipes from TheMealDB, ranked by what you liked before." },
  { name: "Checks allergens", job: "Every ingredient. A judge sends it back if anything slipped." },
  { name: "Writes the grocery list", job: "Only what you don't already have." },
  { name: "Puts meals on your calendar", job: "One click per meal to add it to Google Calendar." },
];

export default function Home() {
  return (
    <div className="page home">
      <section className="hero">
        <div className="hero-copy">
          <h1>Week too packed to plan meals? Hand it over :)</h1>
          <p className="hero-lede">
            Tell it what's in your fridge. It finds real recipes, checks each one against your allergies, writes the grocery list and
            schedules the meals. You can watch every step and change the plan while it runs.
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
        <Dial
          cells={EXAMPLE}
          center={["5", "lunches"]}
          caption={"Example request: \u201cI have chicken, rice and spinach. Plan my lunches Monday to Friday at 1pm, with no peanuts.\u201d"}
          animate
        />
      </section>

      <section className="how" aria-labelledby="how-title">
        <h2 id="how-title">What happens when you hand it over</h2>
        <ol className="how-steps">
          {STEPS.map((s) => (
            <li key={s.name}>
              <h3>{s.name}</h3>
              <p>{s.job}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="extras">
        <div>
          <h2>It learns your taste</h2>
          <p>Your allergies and the recipes you liked are saved to your account, so the next plan fits better.</p>
        </div>
        <div>
          <h2>It doesn't stall</h2>
          <p>When a model hits its rate limit, a backup model takes over, and the step says which one did the work.</p>
        </div>
        <div>
          <h2>It gets graded</h2>
          <p>
            Two judges from different model families score every finished run. <Link to="/evals">The scores are public.</Link>
          </p>
        </div>
      </section>
    </div>
  );
}
