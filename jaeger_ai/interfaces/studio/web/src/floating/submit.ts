import { api } from "../api";
import type { State } from "../types";

/** Wait for the existing voice worker's session switch; never send into the old chat. */
export async function readySession(session: string): Promise<State> {
  const deadline = Date.now() + 10000;
  do {
    const state = await api<State>("/api/state");
    if (state.session === session && state.status !== "switching") return state;
    if (state.status !== "switching")
      throw new Error(
        "The conversation changed in another window. Your message has not been sent.",
      );
    await new Promise((resolve) => setTimeout(resolve, 100));
  } while (Date.now() < deadline);
  throw new Error(
    "The conversation is still switching. Your draft is saved here; try again when ready.",
  );
}

export async function floatingSession(options: {
  create: boolean;
  session?: string;
  created: (session: string) => void;
}) {
  let session = options.session;
  if (options.create) {
    const topic = await api<{ session: string }>("/api/topic", {});
    session = topic.session;
    options.created(session); // A failed send can retry without creating another chat.
  }
  if (!session)
    throw new Error("Wait for the conversation to connect before sending.");
  return readySession(session);
}

export async function submitFloating(
  text: string,
  options: Parameters<typeof floatingSession>[0] & { steer: boolean },
) {
  const state = await floatingSession(options);
  return api<{ delivery?: string }>(
    options.steer && state.status === "working"
      ? "/api/chat/steer"
      : "/api/chat",
    { text, session: state.session },
  );
}
