import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { PackGallery } from "./pages/library/PackGallery";
import { shelve, type Pack } from "./packs";
import type { Look } from "./players";

afterEach(cleanup);

const look = (key: string, adapter: string): Look => ({
  pack: "truth", key, name: "Truth", format: "", adapter,
  playable: true, body: true, reason: "",
});

test("a character card exposes its 2D and 3D appearances without hiding either variant", () => {
  const activate = vi.fn();
  const pack: Pack = {
    pack: "truth", name: "Truth", version: "1.0.0", description: "",
    author: "", license: "", card: false, default_representation: "rig_3d",
  };
  const truth = shelve([pack], [look("card", "image"), look("rig_3d", "nori-3d")]);
  render(<PackGallery packs={truth} chosen="truth" worn="truth/rig_3d" changing={false}
    onChoose={vi.fn()} onOpen={vi.fn()} onActivate={activate}/>);
  expect(screen.getByRole("button", { name: "2D · card" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "3D · rig 3d" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "2D · card" }));
  expect(activate).toHaveBeenCalledWith(expect.objectContaining({ pack: "truth", key: "card" }));
});
