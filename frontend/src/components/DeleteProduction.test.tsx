import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithClient } from "../test/renderWithClient";
import { DeleteProductionDialog } from "./DeleteProduction";
import * as projectsApi from "../api/projects";
import type { DeletionPlan } from "../types/project";

function plan(overrides: Partial<DeletionPlan> = {}): DeletionPlan {
  return {
    video_id: "abc", title: "Rain at night", deletable: true, refusals: [],
    remove: ["projects/abc", "research/briefs/abc.json"],
    keep: [{ path: "library", why: "2 item(s) of your own media chosen for this production stay in the library" }],
    cancel_jobs: ["j1"],
    ...overrides,
  };
}

describe("DeleteProductionDialog", () => {
  it("shows what goes and what is kept, and deletes only after the confirming word", async () => {
    vi.spyOn(projectsApi, "getDeletionPlan").mockResolvedValue(plan());
    const remove = vi.spyOn(projectsApi, "deleteProject").mockResolvedValue({
      video_id: "abc", removed: ["projects/abc"], actor: "owner", reason: "", deleted_utc: "",
    });
    const onDeleted = vi.fn();
    renderWithClient(<DeleteProductionDialog videoId="abc" onClose={() => {}} onDeleted={onDeleted} />);

    expect(await screen.findByText(/renders, images, audio/)).toBeInTheDocument();
    expect(screen.getByText(/stay in the library/)).toBeInTheDocument();
    expect(screen.getByText(/1 image job still/)).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Delete permanently" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type delete to confirm"), "delete");
    expect(button).toBeEnabled();
    await userEvent.click(button);
    await waitFor(() => expect(remove).toHaveBeenCalledWith("abc", ""));
    await waitFor(() => expect(onDeleted).toHaveBeenCalled());
  });

  it("explains a refusal and offers no way to confirm", async () => {
    vi.spyOn(projectsApi, "getDeletionPlan").mockResolvedValue(
      plan({ deletable: false, refusals: ["produce is still running for this production."] }),
    );
    renderWithClient(<DeleteProductionDialog videoId="abc" onClose={() => {}} />);
    expect(await screen.findByText(/produce is still running/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Type delete to confirm")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete permanently" })).toBeDisabled();
  });
});
