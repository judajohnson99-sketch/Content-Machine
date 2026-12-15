import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { GoalComposer } from "./GoalComposer";
import * as conceptsApi from "../../api/concepts";
import * as pipelineApi from "../../api/pipeline";

function renderComposer() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<GoalComposer />} />
          <Route path="/projects/:videoId" element={<p>workspace</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const result = {
  project: { video_id: "vid", selected_title: null, concept_id: null, niche: null,
    overall_status: "DRAFT", created_utc: null },
  plan: { title_pattern: "A title" }, concept_id: "c", brief: {},
} as unknown as conceptsApi.GoalResult;

function stubMatchMedia(matches: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches, media: query, addEventListener() {}, removeEventListener() {},
    addListener() {}, removeListener() {}, onchange: null, dispatchEvent: () => false,
  }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("GoalComposer phone mode", () => {
  it("is off on a wide screen and sends the default compute mode", async () => {
    stubMatchMedia(false);
    const create = vi.spyOn(conceptsApi, "createFromGoal").mockResolvedValue(result);
    vi.spyOn(pipelineApi, "triggerStage").mockResolvedValue({} as never);
    renderComposer();
    const toggle = screen.getByRole("checkbox", { name: /phone mode/i });
    expect(toggle).not.toBeChecked();
    await userEvent.type(screen.getByLabelText("Production goal"), "a calm rainy window study session");
    await userEvent.click(screen.getByRole("button", { name: /create & produce/i }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0].compute).toBe("default");
  });

  it("is on by default on a narrow screen and sends cloud-only", async () => {
    stubMatchMedia(true);
    const create = vi.spyOn(conceptsApi, "createFromGoal").mockResolvedValue(result);
    vi.spyOn(pipelineApi, "triggerStage").mockResolvedValue({} as never);
    renderComposer();
    expect(screen.getByRole("checkbox", { name: /phone mode/i })).toBeChecked();
    await userEvent.type(screen.getByLabelText("Production goal"), "a calm rainy window study session");
    await userEvent.click(screen.getByRole("button", { name: /create & produce/i }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0].compute).toBe("cloud-only");
  });
});
