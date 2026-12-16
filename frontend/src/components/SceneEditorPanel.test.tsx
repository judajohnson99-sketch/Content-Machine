import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithClient } from "../test/renderWithClient";
import { SceneEditorPanel } from "./SceneEditorPanel";
import * as assetsApi from "../api/assets";
import * as editorApi from "../api/editor";
import { ApiError } from "../api/client";
import type { ProjectAssets } from "../types/assets";

const scene = (id: string, extra = {}) => ({
  scene_id: id, section: "intro", duration_seconds: 4, motion: null, transition: null,
  image: `images/${id}.png`, job_id: null, media_kind: "image", trim_start_seconds: 0, text: null, ...extra,
});

const ASSETS = {
  storyboard: { scene_count: 3, timeline_seconds: 12, scenes: [
    scene("s01"), scene("s02", { media_kind: "video", trim_start_seconds: 2 }), scene("s03"),
  ] },
} as unknown as ProjectAssets;

const RESULT = { video_id: "proof", operation: "x", scene_id: null, timeline_seconds: 12,
  scenes: [], stale_stages: ["render"] };

describe("SceneEditorPanel", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(assetsApi, "getAssets").mockResolvedValue(ASSETS);
  });

  it("moves a shot by sending the whole new order, then offers to re-render", async () => {
    const edit = vi.spyOn(editorApi, "editStoryboard").mockResolvedValue(RESULT);
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    await userEvent.click(await screen.findByRole("button", { name: "Move s02 earlier" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("proof",
      { operation: "reorder", scene_ids: ["s02", "s01", "s03"] }));
    expect(await screen.findByRole("status", { name: "Render out of date" })).toHaveTextContent("not been re-rendered");
    expect(screen.getByRole("button", { name: "Render the edited film" })).toBeInTheDocument();
  });

  it("cannot move the first shot earlier or the last later", async () => {
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    expect(await screen.findByRole("button", { name: "Move s01 earlier" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move s03 later" })).toBeDisabled();
  });

  it("sets a shot's length", async () => {
    const edit = vi.spyOn(editorApi, "editStoryboard").mockResolvedValue(RESULT);
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    const field = await screen.findByLabelText("Seconds for s01");
    await userEvent.clear(field);
    await userEvent.type(field, "7.5");
    await userEvent.click(screen.getAllByRole("button", { name: "Set length" })[0]);
    await waitFor(() => expect(edit).toHaveBeenCalledWith("proof",
      { operation: "set_duration", scene_id: "s01", duration_seconds: 7.5 }));
  });

  it("offers a clip start only for footage", async () => {
    const edit = vi.spyOn(editorApi, "editStoryboard").mockResolvedValue(RESULT);
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    await screen.findByLabelText("Clip start for s02");
    expect(screen.queryByLabelText("Clip start for s01")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Set start" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("proof",
      { operation: "set_trim", scene_id: "s02", trim_start_seconds: 2 }));
  });

  it("saves words on a shot and removes them when emptied", async () => {
    const edit = vi.spyOn(editorApi, "editStoryboard").mockResolvedValue(RESULT);
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    await userEvent.type(await screen.findByLabelText("Text for s03"), "Rain on glass");
    await userEvent.selectOptions(screen.getByLabelText("Text position for s03"), "top");
    await userEvent.click(screen.getAllByRole("button", { name: "Save text" })[0]);
    await waitFor(() => expect(edit).toHaveBeenCalledWith("proof", {
      operation: "set_text", scene_id: "s03",
      text: { content: "Rain on glass", position: "top", start_seconds: 0, end_seconds: 4 } }));
    expect(screen.getAllByRole("button", { name: "Remove text" }).length).toBe(2);
  });

  it("shows the server's reason when an edit is refused", async () => {
    vi.spyOn(editorApi, "editStoryboard").mockRejectedValue(new ApiError(400, "only footage can be trimmed"));
    renderWithClient(<SceneEditorPanel videoId="proof" />);
    await userEvent.click((await screen.findAllByRole("button", { name: "Set length" }))[0]);
    expect(await screen.findByRole("alert")).toHaveTextContent("only footage can be trimmed");
    expect(screen.queryByRole("status", { name: "Render out of date" })).toBeNull();
  });
});
