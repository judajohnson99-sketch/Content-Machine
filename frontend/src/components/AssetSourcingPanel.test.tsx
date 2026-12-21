import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { renderWithClient } from "../test/renderWithClient";
import { AssetSourcingPanel } from "./AssetSourcingPanel";
import * as projectsApi from "../api/projects";
import * as libraryApi from "../api/library";
import type { AssetSourcing } from "../types/project";

const sourcing: AssetSourcing = {
  video_id: "abc", mode: "automatic",
  pictures: { source: "comfyui_queued", require_depicted: true, reason: "Generated with ComfyUI. home-gpu-01 is offline - the image jobs wait for it." },
  last_decision: null, procedural_acceptable: false,
  sound: { music: "generated", ambience: "library", sfx: "generated" },
  providers: {
    comfyui: { available: false, enrolled: true, state: "worker_offline", detail: "home-gpu-01 is offline" },
    licensed: { available: true, provider: "Openverse", detail: "" },
    library: { available: true, images: 12, audio: 4 },
  },
};

function renderPanel() {
  return renderWithClient(
    <MemoryRouter>
      <AssetSourcingPanel videoId="abc" busy={false} busyReason="busy" hasStoryboard searchHint="rain" />
    </MemoryRouter>,
  );
}

describe("AssetSourcingPanel", () => {
  it("says what the next produce will do, and with which provider availability", async () => {
    vi.spyOn(projectsApi, "getSourcing").mockResolvedValue(sourcing);
    vi.spyOn(libraryApi, "getOwnerMedia").mockResolvedValue({
      updated_utc: null, actor: null, problems: [], stale_stages: [],
      roles: { visuals: { label: "", count: 0, entries: [] }, music: { label: "", count: 0, entries: [] },
               ambience: { label: "", count: 0, entries: [] }, sfx: { label: "", count: 0, entries: [] } },
    } as never);
    renderPanel();
    expect(await screen.findByText(/the image jobs wait for it/)).toBeInTheDocument();
    expect(screen.getByText("ComfyUI, queued for the creator computer")).toBeInTheDocument();
    expect(screen.getByText(/your ambience/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Let Content Machine decide/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("offline - will wait")).toBeInTheDocument();
  });

  it("stores an override as the production's picture source", async () => {
    vi.spyOn(projectsApi, "getSourcing").mockResolvedValue(sourcing);
    const choose = vi.spyOn(projectsApi, "setPictureSource").mockResolvedValue({ ...sourcing, mode: "library" });
    renderPanel();
    await userEvent.click(await screen.findByRole("radio", { name: /Only media I choose/ }));
    await waitFor(() => expect(choose).toHaveBeenCalledWith("abc", "library"));
  });
});
