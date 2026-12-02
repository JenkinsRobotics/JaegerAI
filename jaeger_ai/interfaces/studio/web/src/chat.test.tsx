import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplyMarkdown } from "./ReplyMarkdown";
import { ChatControls } from "./ChatControls";
import type { Settings, State } from "./App";
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

test("Nexus markdown formats replies and cannot execute model HTML or unsafe links", () => {
  const {container}=render(<ReplyMarkdown text={'**Hello**\n\n- one\n- two\n\n[unsafe](javascript:alert(1))\n\n<script>alert(1)</script>\n\n![image](https://example.com/tracker.png)'} streaming={false}/>);
  expect(container.querySelector('strong')?.textContent).toBe('Hello');
  expect(container.querySelectorAll('li')).toHaveLength(2);
  expect(container.querySelector('script,img,a')).toBeNull();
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
