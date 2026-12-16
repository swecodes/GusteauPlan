import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type RunDetail, type RunEvent, type RunResult, type Task } from "./api";

export type Status = "idle" | "planning" | "review" | "running" | "done" | "stopped" | "error";

export interface Review {
  plan: { tasks: Task[] };
  keyword_proposals: Record<string, string[]>;
}

const LIVE: Status[] = ["planning", "review", "running"];

/** One run: live events over SSE while it runs, or the saved result for an old run. */
export function useRun() {
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<Status>("idle");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [review, setReview] = useState<Review | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [goal, setGoal] = useState("");
  const [message, setMessage] = useState("");
  const source = useRef<EventSource | null>(null);

  const close = () => {
    source.current?.close();
    source.current = null;
  };

  const loadSaved = useCallback(async (id: string) => {
    const run = await api<RunDetail>(`/runs/${id}`);
    setGoal(run.goal);
    setResult(run.plan ? (run as RunResult) : null);
    setStatus(LIVE.includes(run.status as Status) ? "error" : (run.status as Status));
    if (LIVE.includes(run.status as Status)) setMessage("This run was interrupted. Start a new plan or rerun a step.");
  }, []);

  const listen = useCallback(
    (id: string) => {
      close();
      setEvents([]);
      const es = new EventSource(`/api/runs/${id}/events`);
      source.current = es;
      es.onmessage = (m) => {
        const event = JSON.parse(m.data) as RunEvent;
        setEvents((prev) => [...prev, event]);
        if (event.type === "review") {
          setReview(event as unknown as Review);
          setStatus("review");
        } else if (event.type === "step_started" && event.task_id !== undefined) {
          setStatus("running");
        } else if (event.type === "final") {
          setResult(event as unknown as RunResult);
          setStatus("done");
          close();
        } else if (event.type === "stopped" || event.type === "error") {
          setStatus(event.type);
          setMessage(String(event.message ?? ""));
          close();
        }
      };
      es.onerror = () => {
        // The live stream is gone (finished long ago, or the server restarted): show what was saved.
        close();
        loadSaved(id).catch(() => setMessage("Couldn't load this run."));
      };
    },
    [loadSaved],
  );

  const open = useCallback(
    async (id: string) => {
      setRunId(id);
      setResult(null);
      setReview(null);
      setMessage("");
      try {
        const run = await api<RunDetail>(`/runs/${id}`);
        setGoal(run.goal);
        if (LIVE.includes(run.status as Status)) {
          setStatus(run.status as Status);
          listen(id);
        } else {
          setEvents([]);
          setResult(run.plan ? (run as RunResult) : null);
          setStatus(run.status as Status);
        }
      } catch (e) {
        setStatus("error");
        setMessage(e instanceof ApiError ? e.message : "Couldn't load this run.");
      }
    },
    [listen],
  );

  const started = useCallback(
    (id: string, text: string) => {
      setRunId(id);
      setGoal(text);
      setResult(null);
      setReview(null);
      setMessage("");
      setStatus("planning");
      listen(id);
    },
    [listen],
  );

  const reset = useCallback(() => {
    close();
    setRunId(null);
    setStatus("idle");
    setEvents([]);
    setReview(null);
    setResult(null);
    setGoal("");
    setMessage("");
  }, []);

  useEffect(() => close, []);

  return { runId, status, setStatus, events, review, result, goal, message, setMessage, open, started, listen, reset };
}
