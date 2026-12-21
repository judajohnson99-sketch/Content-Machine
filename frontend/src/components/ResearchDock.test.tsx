import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithClient } from "../test/renderWithClient";
import { ResearchDock } from "./ResearchDock";
import * as researchApi from "../api/research";
import * as pipelineApi from "../api/pipeline";
import type { ProjectDetail } from "../types/project";

const project: ProjectDetail = { video_id: "abc", selected_title: "T", status: {} };

describe("ResearchDock", () => {
  it("surfaces a research failure with its reason instead of calling it unnecessary", async () => {
    vi.spyOn(researchApi, "getResearchFindings").mockResolvedValue(null);
    renderWithClient(
      <ResearchDock videoId="abc" busy={false} onOpen={() => {}}
        project={{ ...project, status: { competitor_research: "FAILED", research_error: "no search provider selected" } }} />,
    );
    expect(await screen.findByText("Research failed")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("no search provider selected");
    expect(screen.getByRole("button", { name: "Retry research" })).toBeEnabled();
  });

  it("asks a question through the research stage", async () => {
    vi.spyOn(researchApi, "getResearchFindings").mockResolvedValue({
      video_id: "abc", brief_niche: "sleep", provider: "youtube", researched_utc: "2026-10-08T00:00:00Z",
      findings: [{ finding_id: "f", kind: "observation", topic: "audio", statement: "s", source_url: "https://x.test",
                   source_title: "x", confidence: "VERIFIED", derived_utc: "" }],
      questions: [],
    });
    const trigger = vi.spyOn(pipelineApi, "triggerStage").mockResolvedValue({} as never);
    renderWithClient(<ResearchDock videoId="abc" busy={false} onOpen={() => {}} project={project} />);
    expect(await screen.findByText("1 sourced finding")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Ask a research question or paste a YouTube link"), "how loud is thunder");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(trigger).toHaveBeenCalledWith("abc", "research", expect.any(String), { question: "how loud is thunder" }));
  });
});
