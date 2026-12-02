/** Correlate the body's sequential event stream for the shared Activity view.
 * These window-local turn IDs are presentation only, never persisted task IDs.
 */
import { object, type ActivityEvent } from "../activity/model";
import type { AgentEvent } from "./chat";

export function bodyActivity() {
  let sequence = 0,
    current = "",
    lastUser = "",
    closed = true;
  return (event: AgentEvent): ActivityEvent | null => {
    if (!event.event || ["audio", "mic"].includes(event.event)) return null;
    if (event.event === "user") {
      if (!closed && event.text === lastUser) return null; // Typed message echo.
      current = `body-turn-${++sequence}`;
      lastUser = event.text || "";
      closed = false;
    } else if (!current || closed) {
      current = `body-turn-${++sequence}`;
      closed = false;
    }
    const data = object(event.data);
    let mapped = event;
    if (event.event === "tool" && !data.phase)
      mapped = {
        ...event,
        data: { ...data, phase: "result", result: data.result ?? event.data },
      };
    if (["state", "feeling"].includes(event.event))
      mapped = { ...event, event: "thinking" };
    if (event.event === "status")
      mapped = {
        ...event,
        event: event.text?.startsWith("error") ? "error" : "thinking",
      };
    if (event.event === "done") closed = true;
    return { ...mapped, request_id: current, at: Date.now() / 1000 };
  };
}
