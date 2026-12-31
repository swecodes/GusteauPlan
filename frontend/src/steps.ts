import type { Executor, RunEvent, RunResult, Task } from "./api";

import type { Cells, TrackStatus } from "./components/Dial";

export interface Step {
  key: string;
  name: string;
  title: string;
  status: TrackStatus;
  taskId?: number;
  executor?: Executor;
  lines: string[];
  model?: string;
  switchReason?: string;
  seconds?: number;
  output?: string;
}

export const STEP_NAME: Record<string, string> = {
  perceive: "Read your request",
  read_photo: "Read your request",
  planner: "Plan the steps",
  review: "Your OK",
  recipe_search: "Find recipes",
  safety_check: "Allergy check",
  grocery_list: "Grocery list",
  meal_schedule: "Calendar",
  finish: "Final answer",
};

const TOOL_LABEL: Record<string, string> = {
  search_recipes: "Recipe search",
  check_allergens: "Allergen check",
  calculate_grocery_list: "Grocery math",
  get_nutrition: "Nutrition lookup",
  create_meal_schedule: "Calendar",
};

/** Turns the run's events (or a saved result) into the list of steps. */
export function buildSteps(events: RunEvent[], tasks: Task[], result: RunResult | null, reviewing: boolean): Step[] {
  const head: Step[] = [
    { key: "in", name: STEP_NAME.perceive, title: "Pull out ingredients, allergies and times", status: "waiting", lines: [] },
    { key: "plan", name: STEP_NAME.planner, title: "Break the job into steps", status: "waiting", lines: [] },
    { key: "you", name: STEP_NAME.review, title: "Check the plan and approve it", status: reviewing ? "needs-you" : "waiting", lines: [] },
  ];
  const steps: Step[] = tasks.map((t) => ({
    key: `task-${t.id}`,
    name: STEP_NAME[t.executor],
    title: t.description,
    status: "waiting",
    taskId: t.id,
    executor: t.executor,
    lines: [],
  }));
  const tail: Step = { key: "final", name: STEP_NAME.finish, title: "Write up the plan for you", status: "waiting", lines: [] };
  const all = [...head, ...steps, tail];
  const byTask = (id: unknown) => all.find((t) => t.taskId === id);
  const byExecutor: Record<string, Step> ={ perceive: head[0], read_photo: head[0], planner: head[1], finish: tail };

  if (result && events.length === 0) {
    // A saved run: everything that has a result is done.
    head.forEach((t) => (t.status = "done"));
    for (const s of result.steps) {
      const t = byTask(s.task_id);
      if (!t) continue;
      Object.assign(t, { status: s.succeeded ? "done" : "failed", model: s.model, switchReason: s.switch_reason, seconds: s.seconds, output: s.output });
    }
    if (result.final_output) tail.status = "done";
    return all;
  }

  let current: Step | undefined;
  for (const e of events) {
    const target = e.task_id !== undefined ? byTask(e.task_id) : byExecutor[String(e.executor)];
    switch (e.type) {
      case "step_started":
        if (target) {
          target.status = "active";
          if (typeof e.description === "string") target.title = e.description;
          current = target;
        }
        if (e.task_id !== undefined) head[2].status = "done";
        break;
      case "step_done":
        if (target) {
          target.status = e.succeeded ? "done" : "failed";
          target.model = e.model as string | undefined;
          target.switchReason = e.switch_reason as string | undefined;
          target.seconds = e.seconds as number | undefined;
          target.output = e.output as string | undefined;
        }
        break;
      case "review":
        head[2].status = "needs-you";
        break;
      case "tool":
        current?.lines.push(`${TOOL_LABEL[String(e.name)] ?? e.name}: ${e.summary}`);
        break;
      case "note":
        current?.lines.push(String(e.text));
        break;
      case "judge":
        byTask(e.task_id)?.lines.push(`Judge, attempt ${e.attempt}: ${e.score}/5. ${e.critique}`);
        break;
      case "retry":
        byTask(e.task_id)?.lines.push(`Trying again with the judge's note`);
        break;
    }
  }
  return all;
}

/** One plain line per event for the kitchen log. */
export function logLine(e: RunEvent): string | null {
  const station = e.task_id !== undefined ? `Step ${e.task_id}` : STEP_NAME[String(e.executor)] ?? "";
  switch (e.type) {
    case "step_started":
      return `${station} started`;
    case "step_done": {
      const model = e.model ? ` on ${e.model}` : "";
      const switched = e.switch_reason ? ` (backup model after ${e.switch_reason})` : "";
      return `${station} ${e.succeeded ? "finished" : "failed"}${e.seconds ? ` in ${e.seconds}s` : ""}${model}${switched}`;
    }
    case "tool":
      return `${TOOL_LABEL[String(e.name)] ?? e.name}: ${e.summary}`;
    case "note":
      return String(e.text);
    case "judge":
      return `Judge scored step ${e.task_id} ${e.score}/5: ${e.critique}`;
    case "retry":
      return `Step ${e.task_id} is trying again`;
    case "review":
      return "Plan ready, waiting for your OK";
    case "final":
      return "Answer ready";
    case "stopped":
    case "error":
      return String(e.message);
    default:
      return null;
  }
}

/** Places calendar events on the week dial: weekday by date, ring by meal name (or by hour if unnamed). */
export function mealCells(events: { title: string; start: string }[]): Cells {
  const cells: Cells = {};
  for (const e of events) {
    const date = new Date(e.start);
    if (Number.isNaN(date.getTime())) continue;
    const day = (date.getDay() + 6) % 7;
    const [kind, ...rest] = e.title.split(":");
    const named = ["breakfast", "lunch", "dinner"].indexOf(kind.trim().toLowerCase());
    const hour = date.getHours();
    const slot = named >= 0 ? named : hour < 11 ? 0 : hour < 16 ? 1 : 2;
    cells[`${day}-${slot}`] = (named >= 0 ? rest.join(":") : e.title).trim();
  }
  return cells;
}
