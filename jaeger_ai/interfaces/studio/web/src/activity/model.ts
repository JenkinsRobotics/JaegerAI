export type ActivityEvent = {
  id?: number;
  request_id?: string;
  event?: string;
  text?: string;
  data?: unknown;
  at?: number;
};
export type FileChange = {
  path: string;
  kind: string;
  diff?: string;
  added?: number;
  removed?: number;
  truncated?: boolean;
  note?: string;
};
export type ToolStep = {
  kind: "tool";
  id: string;
  name: string;
  args?: unknown;
  result?: unknown;
  files: FileChange[];
  status: string;
  elapsed?: number;
  at?: number;
  helper?: string;
};
export type NoteStep = {
  kind: "note";
  id: string;
  label: string;
  text: string;
  event: string;
  at?: number;
};
export type Step = ToolStep | NoteStep;
export type Turn = {
  id: string;
  title: string;
  status: string;
  steps: Step[];
  at?: number;
};
export const object = (value: unknown): Record<string, any> =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, any>)
    : {};
export function payload(event: ActivityEvent) {
  const value = object(event.data);
  if (typeof value.detail !== "string") return value;
  try {
    return { ...value, ...object(JSON.parse(value.detail)) };
  } catch {
    return { ...value, result: value.detail };
  }
}
export const text = (value: unknown): string =>
  typeof value === "string"
    ? value
    : value == null
      ? ""
      : JSON.stringify(value, null, 2);
export function resultObject(step: ToolStep) {
  if (typeof step.result === "string") {
    try {
      return object(JSON.parse(step.result));
    } catch {
      return {};
    }
  }
  return object(step.result);
}
export const command = (step: ToolStep) => {
  const args = object(step.args),
    result = resultObject(step);
  return String(
    args.command ??
      args.cmd ??
      result.command ??
      (["run_python", "run_in_venv"].includes(step.name)
        ? (args.code ?? "")
        : ""),
  );
};
export const path = (step: ToolStep) =>
  String(
    object(step.args).path ??
      object(step.args).file_path ??
      object(step.args).dst ??
      "",
  );
export const duration = (seconds?: number) =>
  seconds == null
    ? ""
    : seconds < 1
      ? `${Math.round(seconds * 1000)} ms`
      : `${seconds.toFixed(1)} s`;
const failed = (result: Record<string, any>) =>
  result.ok === false ||
  Boolean(result.error) ||
  ["written", "appended", "edited", "deleted", "copied", "moved"].some(
    (key) => result[key] === false,
  );

export function turns(events: ActivityEvent[]): Turn[] {
  const groups = new Map<string, ActivityEvent[]>();
  for (const e of events)
    if (e.request_id)
      groups.set(e.request_id, [...(groups.get(e.request_id) || []), e]);
  return [...groups].reverse().map(([id, items]) => {
    const steps: Step[] = [],
      calls = new Map<string, ToolStep>(),
      legacy = new Map<string, ToolStep[]>(),
      helpers = new Map<string, string>();
    for (const [index, e] of items.entries()) {
      const data = payload(e),
        name = e.text || data.name || "Unknown tool";
      if (e.event === "helper" && data.id) helpers.set(data.id, data.status);
      if (e.event === "tool") {
        const queue = legacy.get(name) || [];
        let step = data.call_id
          ? calls.get(data.call_id)
          : data.phase !== "start"
            ? queue[0]
            : undefined;
        if (!step) {
          step = {
            kind: "tool",
            id: data.call_id || `legacy-${index}`,
            name,
            files: [],
            status: "running",
            at: e.at,
            helper: data.helper_id,
          };
          steps.push(step);
          calls.set(step.id, step);
          if (!data.call_id) {
            queue.push(step);
            legacy.set(name, queue);
          }
        }
        if (data.phase === "start")
          step.args = data.arguments ?? data.value ?? data.detail;
        if (typeof data.elapsed_s === "number") step.elapsed = data.elapsed_s;
        if (data.phase === "done") step.status = "completed";
        if (data.phase === "result") {
          step.result = data.result ?? data.value ?? data;
          step.files = Array.isArray(data.files)
            ? data.files.filter(
                (f) =>
                  typeof f?.path === "string" &&
                  typeof f?.kind === "string" &&
                  f.kind,
              )
            : [];
          const result = resultObject(step);
          step.status = result.interrupted
            ? "interrupted"
            : result.duplicate_of
              ? "reused"
              : failed(data) || failed(result)
                ? "failed"
                : "completed";
          if (!data.call_id) queue.shift();
        }
      } else if (
        ["thinking", "model_step", "helper", "steer", "error"].includes(
          e.event || "",
        )
      ) {
        const chunk =
          e.event === "helper"
            ? [data.task, data.id].filter(Boolean).join("\n")
            : e.text || text(e.data);
        const prev = steps[steps.length - 1];
        if (e.event === "thinking" && prev?.kind === "note" && prev.event === "thinking") {
          if (chunk && chunk.trim() !== "Thinking…") {
            prev.text = prev.text === "Thinking…" ? chunk : `${prev.text}${chunk}`;
          }
          continue;
        }
        const label =
          e.event === "steer"
            ? "Steering applied"
            : e.event === "thinking"
              ? "Reasoning"
              : e.event === "helper"
                ? `Helper · ${data.status || "update"}`
                : e.event === "error"
                  ? "Error"
                  : e.text || "Model round";
        steps.push({
          kind: "note",
          id: `note-${index}`,
          label,
          event: e.event!,
          at: e.at,
          text: chunk,
        });
      }
    }
    const done = [...items].reverse().find((e) => e.event === "done"),
      answer = [...items].reverse().find((e) => e.event === "assistant");
    const outcome = done
      ? payload(done).outcome || (answer && payload(answer).outcome)
      : undefined;
    const helpersRunning = [...helpers.values()].some(
      (s) => s === "running" || s === "queued",
    );
    const status =
      outcome === "interrupted"
        ? "Interrupted"
        : outcome === "failed" || items.some((e) => e.event === "error")
          ? "Failed"
          : outcome === "incomplete"
            ? "Incomplete"
            : done
              ? helpersRunning
                ? "Helpers working"
                : "Finished"
              : "In progress";
    for (const step of steps)
      if (
        step.kind === "tool" &&
        step.status === "running" &&
        done &&
        (!step.helper ||
          !["running", "queued"].includes(helpers.get(step.helper) || ""))
      )
        step.status = "unconfirmed";
    return {
      id,
      title: items.find((e) => e.event === "user")?.text || "Agent task",
      status,
      steps,
      at: items[0]?.at,
    };
  });
}
export type Filter = "All" | "Tools" | "Files" | "Commands" | "Errors";
export function matches(step: Step, filter: Filter, query: string) {
  const category =
    filter === "All" ||
    (filter === "Tools" && step.kind === "tool") ||
    (filter === "Files" &&
      step.kind === "tool" &&
      (step.files.length > 0 || Boolean(path(step)))) ||
    (filter === "Commands" && step.kind === "tool" && Boolean(command(step))) ||
    (filter === "Errors" &&
      (step.kind === "note"
        ? step.event === "error"
        : step.status === "failed" || step.status === "interrupted"));
  return category && text(step).toLowerCase().includes(query.toLowerCase());
}
