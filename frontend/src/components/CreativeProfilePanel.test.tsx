import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithClient } from "../test/renderWithClient";
import { CreativeProfilePanel } from "./CreativeProfilePanel";
import * as researchApi from "../api/research";
import type { CreativeProfile } from "../types/research";

const profile: CreativeProfile = {
  niche: "coffee_brewing", format: "a narrated explainer", audience: "home baristas",
  search: ["how coffee is roasted"], factual: true, subject: "coffee roasting",
  style: { visual: "warm kitchen light", audio: "soft guitar", tone: "curious",
           pacing: "moderate", editing: "mixed" },
  structure: "explainer_slideshow", narration: "narrated", origin: "goal",
  edited_fields: [], edited_utc: null, concept_id: "abc", shared_concept: false, pending: null,
};

describe("CreativeProfilePanel", () => {
  it("shows what was inferred, in plain words", async () => {
    vi.spyOn(researchApi, "getProfile").mockResolvedValue(profile);
    renderWithClient(<CreativeProfilePanel videoId="abc" />);
    expect(await screen.findByDisplayValue("coffee brewing")).toBeInTheDocument();
    expect(screen.getByText("Inferred from your goal")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Moderate" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: "Save profile" })).toBeDisabled();
  });

  it("sends only what changed and shows what the next Produce redoes", async () => {
    vi.spyOn(researchApi, "getProfile").mockResolvedValue(profile);
    const save = vi.spyOn(researchApi, "saveProfile").mockResolvedValue({
      ...profile, style: { ...profile.style, pacing: "brisk" }, edited_fields: ["pacing"],
      pending: { changed: ["pacing"], force_research: false, force_creative: false, utc: "" },
    });
    renderWithClient(<CreativeProfilePanel videoId="abc" />);
    await userEvent.click(await screen.findByRole("radio", { name: "Brisk" }));
    await userEvent.click(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("abc", { style: { pacing: "brisk" } }));
    expect(await screen.findByText(/Changed pacing/)).toBeInTheDocument();
  });

  it("asks for a niche when the production has none", async () => {
    vi.spyOn(researchApi, "getProfile").mockResolvedValue({ ...profile, niche: "", origin: "none" });
    renderWithClient(<CreativeProfilePanel videoId="abc" />);
    expect(await screen.findByText(/Name its niche/)).toBeInTheDocument();
  });
});
