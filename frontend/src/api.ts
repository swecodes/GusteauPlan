// Every call goes to /api on the same site (Vite proxy locally, host rewrite in production).

export type Executor = "recipe_search" | "safety_check" | "grocery_list" | "meal_schedule";

export interface Task {
  id: number;
  description: string;
  executor: Executor;
}

export interface StepResult {
  task_id: number;
  succeeded: boolean;
  output: string;
  model: string;
  switch_reason: string;
  seconds: number;
}

export interface Recipe {
  id: string;
  name: string;
  cuisine: string | null;
  category: string | null;
  source: string;
  image: string;
  ingredients: { name: string; measure: string }[];
}

export interface CalendarEvent {
  title: string;
  start: string;
  end: string;
  google_calendar_url: string;
}

export interface RunResult {
  final_output: string | null;
  plan: { tasks: Task[] } | null;
  steps: StepResult[];
  recipes: Recipe[];
  calendar_events: CalendarEvent[];
  safety_scores: number[];
}

export interface RunEvent {
  type: string;
  at: string;
  [key: string]: unknown;
}

export interface RunSummary {
  run_id: string;
  goal: string;
  created: string;
  status: string;
  recipes?: string[];
}

export type RunDetail = RunSummary & Partial<RunResult>;

export interface Me {
  id: string;
  name: string;
  guest: boolean; // trial visitor, not signed in with Google
  is_admin: boolean;
}

export interface Evals {
  runs_judged: number;
  avg_gemini: number | null;
  avg_groq: number | null;
  avg_jury: number | null;
  pct_safe: number | null;
  first_try_safety_pass_rate: number | null;
  exact_agreement: number | null;
  weighted_kappa: number | null;
  score_counts: { gemini: Record<string, number>; groq: Record<string, number> };
  daily: { date: string; runs: number; avg_jury: number | null }[];
}

export interface Constraints {
  allergies: { name: string; keywords: string }[];
  avoid: string[];
}

export interface Lesson {
  id: string;
  text: string;
  created: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isJson = init.body !== undefined && !(init.body instanceof FormData);
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: { ...(isJson ? { "Content-Type": "application/json" } : {}), ...init.headers },
  });
  if (!response.ok) {
    let detail = "Something went wrong. Try again in a minute.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* keep the default message */
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

/** "gemini-3.5-flash-lite" -> "Gemini 3.5 Flash Lite", "qwen/qwen3.8-27b" -> "Qwen3.8 27b" */
export function prettyModel(model: string): string {
  if (!model) return "";
  const name = model.split("/").pop() ?? model;
  return name
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
