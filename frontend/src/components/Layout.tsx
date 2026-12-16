import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";
import "./Layout.css";

export default function Layout() {
  const { me, signOut } = useAuth();
  return (
    <>
      <header className="page site-header">
        <NavLink to="/" className="wordmark">
          Gusteau Plan
        </NavLink>
        <nav aria-label="Main" className="site-nav">
          <NavLink to="/planner">Planner</NavLink>
          <NavLink to="/evals">Evals</NavLink>
          <NavLink to="/runs">My runs</NavLink>
          {me && (
            <button type="button" className="btn btn-secondary" onClick={signOut}>
              Sign out
            </button>
          )}
        </nav>
      </header>
      <main>
        <Outlet />
      </main>
      <footer className="page site-footer">
        <p>Built by Shwetha.</p>
        <p>
          Recipes from <a href="https://www.themealdb.com">TheMealDB</a>, nutrition from{" "}
          <a href="https://fdc.nal.usda.gov">USDA FoodData Central</a>.{" "}
          <a href="https://github.com/swecodes/GusteauPlan">Source on GitHub</a>
        </p>
      </footer>
    </>
  );
}
