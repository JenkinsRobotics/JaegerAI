import React, { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplyMarkdown } from "./ReplyMarkdown";
import { ChatControls } from "./ChatControls";
import { setStudioOperatorHostAvailable } from "./canonical/wsTransportFlag";
import { useSpellingCoach } from "./chat/SpellingCoach";
import type { Settings, State } from "./App";
afterEach(() => { setStudioOperatorHostAvailable(false); cleanup(); vi.unstubAllGlobals(); });

test("Nexus markdown formats replies and cannot execute model HTML or unsafe links", () => {
  const {container}=render(<ReplyMarkdown text={'**Hello**\n\n- one\n- two\n\n[unsafe](javascript:alert(1))\n\n<script>alert(1)</script>\n\n![image](https://example.com/tracker.png)'} streaming={false}/>);
  expect(container.querySelector('strong')?.textContent).toBe('Hello');
  expect(container.querySelectorAll('li')).toHaveLength(2);
  expect(container.querySelector('script,img,a')).toBeNull();
});

test("ReplyMarkdown renders authorized local library previews and Mermaid figures", () => {
  const {container}=render(<ReplyMarkdown text={'Summary.\n\n```mermaid\nflowchart LR\n  A[Mic] --> B[Steer]\n```\n\n![Captured frame](/v1/library/frame.png)'} streaming={false}/>);
  expect(container.querySelector('figure.reply-mermaid')).not.toBeNull();
  const img = container.querySelector('img');
  expect(img?.getAttribute('src')).toBe('/v1/library/frame.png');
});

test("chat speech changes use the inline endpoint and leave conversation navigation alone", async () => {
  const settings={agent:{disabled_tools:[]},voice:{enabled:true,speak_replies:true,voice:'af_heart',microphone_enabled:false},integrations:[]} as unknown as Settings;
  const state={status:'ready',ready:true,model:'gemma',provider:'llama_cpp',queued:0} as State;
  const calls: {url:string;body?:string}[]=[];
  vi.stubGlobal('fetch',vi.fn(async (url:string,options?:RequestInit)=>{
    calls.push({url,body:options?.body as string});
    return {ok:true,json:async()=>url==='/api/tools' ? [] : url==='/api/settings' ? settings : {settings:{...settings,voice:{...settings.voice,speak_replies:false}},state,restarted:false}};
  }));
  const save=vi.fn(), navigate=vi.fn();
  render(<ChatControls settings={settings} state={state} menu="voice" onMenu={navigate} onAttach={vi.fn()} onPage={vi.fn()} onSaved={save}/>);
  await waitFor(()=>expect(screen.getByLabelText('Speak replies')).toBeTruthy());
  fireEvent.click(screen.getByLabelText('Speak replies'));
  await waitFor(()=>expect(save).toHaveBeenCalled());
  expect(calls.find(c=>c.body)?.url).toBe('/api/chat/settings');
  expect(JSON.parse(calls.find(c=>c.body)!.body!)).toEqual({voice:{speak_replies:false}});
  expect(navigate).not.toHaveBeenCalled();
  expect(screen.getByRole('dialog',{name:'Chat voice'})).toBeTruthy();
});

function CoachHarness() {
  const [draft, setDraft] = useState("fix the charicter");
  const coach = useSpellingCoach(draft, setDraft);
  return <div>{coach.panel}<textarea aria-label="Draft" value={draft} onChange={(event) => setDraft(event.target.value)} {...coach.inputProps}/><button onClick={coach.toggle}>ABC</button></div>;
}

test("Studio spelling coach restores suggestions and applies a correction", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({
    ok: true,
    json: async () => ({ issues: [{
      word: "charicter", start: 8, end: 17, suggestions: ["character"], tip: "'a' instead of 'i'",
      options: [{ word: "character", tip: "'a' instead of 'i'", segments: [{ text: "character", kind: "fix" }] }],
    }] }),
  })));
  render(<CoachHarness/>);
  await waitFor(() => expect(screen.getByRole("region", { name: "Spelling Coach" })).toBeTruthy(), { timeout: 1500 });
  fireEvent.click(screen.getByText("character").closest("button")!);
  expect((screen.getByLabelText("Draft") as HTMLTextAreaElement).value).toBe("fix the character");
});

test("ChatControls groups models by Local and Cloud providers, hides non-chat models, and switches models cleanly", async () => {
  setStudioOperatorHostAvailable(true);
  const settings = {
    agent: { model: "mistral-large-4:cloud", provider: "Gateway", disabled_tools: [] },
    voice: { enabled: false, speak_replies: false, voice: "af_heart", microphone_enabled: false },
    integrations: [],
  } as unknown as Settings;
  const state = {
    status: "ready",
    ready: true,
    session: "gateway-sess_custom_tab",
    model: "mistral-large-4:cloud",
    provider: "Gateway",
    product: "jaeger-ai",
    queued: 0,
  } as State;
  const catalog = [
    { id: "mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit", provider: "local_mlx", provider_label: "On-Device MLX", is_cloud: false, residency: "local", chat_capable: false, source: "local_mlx" },
    { id: "nomic-embed-text:latest", provider: "ollama", provider_label: "Ollama (Local)", is_cloud: false, residency: "local", chat_capable: false, source: "ollama" },
    { id: "qwen3.5:9b-omb-64k", provider: "ollama", provider_label: "Ollama (Local)", is_cloud: false, residency: "local", chat_capable: true, size_gb: 6.2, source: "ollama" },
    { id: "gpt-oss:20b", provider: "ollama", provider_label: "Ollama (Local)", is_cloud: false, residency: "local", chat_capable: true, source: "ollama" },
    { id: "gguf:gemma-4-E4B-it-Q4_K_M", provider: "local_gguf", provider_label: "On-Device GGUF", is_cloud: false, residency: "local", chat_capable: true, path: "/models/gemma.gguf", source: "local_gguf" },
    { id: "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp", provider: "omlx_local", provider_label: "oMLX (Local)", is_cloud: false, residency: "local", chat_capable: true, source: "omlx_local" },
    { id: "mistral-large-4:cloud", provider: "ollama_cloud", provider_label: "Ollama Cloud", is_cloud: true, residency: "cloud", chat_capable: true, source: "ollama_cloud" },
    { id: "gemini:gemini-2.5-flash", provider: "gemini", provider_label: "Google Gemini", is_cloud: true, residency: "cloud", chat_capable: true, source: "gemini" },
  ];
  const calls: { url: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    calls.push({ url, body: options?.body as string });
    if (url === "/api/models") return { ok: true, json: async () => catalog };
    if (url === "/api/tools") return { ok: true, json: async () => [] };
    if (url === "/api/settings") return { ok: true, json: async () => settings };
    if (url === "/api/chat/settings") {
      const patch = JSON.parse(String(options?.body || "{}"));
      return {
        ok: true,
        json: async () => ({
          settings: { ...settings, agent: { ...settings.agent, ...patch.agent } },
          // Simulate legacy operator host returning status="starting" on model change;
          // canonical WS mode must preserve ready/status so switching models again stays enabled.
          state: { ...state, status: "starting", ready: false, session: "gateway-sess_jaeger_chat", model: patch.agent.model },
          restarted: true,
        }),
      };
    }
    return { ok: true, json: async () => ({}) };
  }));

  const save = vi.fn();
  const { container } = render(
    <ChatControls settings={settings} state={state} menu="models" onMenu={vi.fn()} onAttach={vi.fn()} onPage={vi.fn()} onSaved={save} />,
  );

  await waitFor(() => expect(screen.getByText("qwen3.5:9b-omb-64k")).toBeTruthy());

  // Non-chat TTS and embedding models are excluded from the chat picker.
  expect(screen.queryByText(/Qwen3-TTS/)).toBeNull();
  expect(screen.queryByText(/nomic-embed-text/)).toBeNull();

  // Local and Cloud sections render with provider sub-groups (and local Ollama gpt-oss stays under Local).
  const localSection = container.querySelector('[data-residency="local"]')!;
  const cloudSection = container.querySelector('[data-residency="cloud"]')!;
  expect(localSection).not.toBeNull();
  expect(cloudSection).not.toBeNull();
  expect(localSection.textContent).toContain("Ollama (Local)");
  expect(localSection.textContent).toContain("gpt-oss:20b");
  expect(localSection.textContent).toContain("oMLX (Local)");
  expect(localSection.textContent).toContain("On-Device GGUF");
  expect(cloudSection.textContent).toContain("Ollama Cloud");
  expect(cloudSection.textContent).toContain("Google Gemini");

  // Local / Cloud scope pills filter cleanly.
  fireEvent.click(screen.getByRole("button", { name: "Local (4)" }));
  expect(container.querySelector('[data-residency="local"]')).not.toBeNull();
  expect(container.querySelector('[data-residency="cloud"]')).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Cloud (2)" }));
  expect(container.querySelector('[data-residency="local"]')).toBeNull();
  expect(container.querySelector('[data-residency="cloud"]')).not.toBeNull();

  // Search by provider name works across all scopes.
  fireEvent.click(screen.getByRole("button", { name: "All (6)" }));
  fireEvent.change(screen.getByLabelText("Search models"), { target: { value: "gemma" } });
  expect(screen.getByText("gguf:gemma-4-E4B-it-Q4_K_M")).toBeTruthy();
  expect(screen.queryByText("gemini:gemini-2.5-flash")).toBeNull();

  // Managed gateway prefix (`gguf:`) selects through Gateway model ID without forcing llama_cpp, preserving WS session.
  fireEvent.click(screen.getByText("gguf:gemma-4-E4B-it-Q4_K_M").closest("button")!);
  await waitFor(() => expect(save).toHaveBeenCalled());
  const write = calls.find(c => c.url === "/api/chat/settings");
  expect(JSON.parse(write!.body!)).toEqual({ agent: { model: "gguf:gemma-4-E4B-it-Q4_K_M", model_path: "" } });
  expect(save.mock.calls[0][1].session).toBe("gateway-sess_custom_tab");
  expect(save.mock.calls[0][1].status).toBe("ready");
  expect(save.mock.calls[0][1].ready).toBe(true);
});

test("ChatControls supports canonical bare-Gateway mode via /v1/models and /v1/models/select", async () => {
  setStudioOperatorHostAvailable(false);
  const settings = {
    agent: { model: "qwen3.5:9b-omb-64k", provider: "ollama", disabled_tools: [] },
    voice: { enabled: false, speak_replies: false, voice: "af_heart", microphone_enabled: false },
    integrations: [],
  } as unknown as Settings;
  const state = {
    status: "ready",
    ready: true,
    session: "gateway-sess_jaeger_chat",
    model: "qwen3.5:9b-omb-64k",
    provider: "ollama",
    product: "jaeger-ai",
    queued: 0,
  } as State;
  const calls: { url: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    calls.push({ url, body: options?.body as string });
    if (url === "/v1/models") {
      return {
        ok: true,
        json: async () => ({
          active: "qwen3.5:9b-omb-64k",
          models: [
            { id: "qwen3.5:9b-omb-64k", provider: "ollama", provider_label: "Ollama (Local)", is_cloud: false, residency: "local", chat_capable: true },
            { id: "gemini:gemini-2.5-flash", provider: "gemini", provider_label: "Google Gemini", is_cloud: true, residency: "cloud", chat_capable: true },
          ],
        }),
      };
    }
    if (url === "/v1/models/select") {
      return { ok: true, json: async () => ({ active: "gemini:gemini-2.5-flash" }) };
    }
    throw new Error(`Unexpected legacy endpoint call in bare-Gateway mode: ${url}`);
  }));

  const save = vi.fn();
  render(
    <ChatControls settings={settings} state={state} menu="models" onMenu={vi.fn()} onAttach={vi.fn()} onPage={vi.fn()} onSaved={save} />,
  );

  await waitFor(() => expect(screen.getByText("gemini:gemini-2.5-flash")).toBeTruthy());
  fireEvent.click(screen.getByText("gemini:gemini-2.5-flash").closest("button")!);
  await waitFor(() => expect(save).toHaveBeenCalled());
  const selectCall = calls.find(c => c.url === "/v1/models/select");
  expect(selectCall).toBeTruthy();
  expect(JSON.parse(selectCall!.body!)).toEqual({ model: "gemini:gemini-2.5-flash" });
  expect(save.mock.calls[0][1].model).toBe("gemini:gemini-2.5-flash");
  expect(save.mock.calls[0][1].provider).toBe("gemini");
});
