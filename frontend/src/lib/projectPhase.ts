// The seven steps a production moves through, as a creator thinks about it:
// Idea → Research → Direction → Assets → Production → Review → Publish.
//
// The pipeline has its own stage vocabulary (research, creative, storyboard,
// scenes, visuals, audio, run, produce). That is the right language for
// debugging a run and the wrong one for "where am I?". This groups them, and
// derives progress from the artefacts on disk rather than from PipelineRun
// rows - a stage run from the CLI leaves no row, but it does leave its
// output, and the artefact is what the gate trusts too.
//
// Presentation only: it computes no verdict and blocks nothing.
import type { ProjectAssets } from "../types/assets";
import type { ProjectDetail, StatusReport } from "../types/project";
import type { LatestRuns } from "../types/pipeline";
import type { FindingsArtifact } from "../types/research";
import { isActive } from "../types/pipeline";

export type StepId = "idea" | "research" | "direction" | "assets" | "production" | "review" | "publish";
export type StepState = "done" | "active" | "todo" | "blocked";

export interface Step {
  id: StepId;
  label: string;
  /** What this step is for, in one line. */
  summary: string;
  state: StepState;
  /** The pipeline stages that make it up, for the technical disclosure. */
  stages: string[];
}

export const STEP_SHAPE: { id: StepId; label: string; summary: string; stages: string[] }[] = [
  { id: "idea", label: "Idea", summary: "What this film is, and for whom", stages: [] },
  { id: "research", label: "Research", summary: "What works in this space, with sources", stages: ["research"] },
  { id: "direction", label: "Direction", summary: "The look, the pacing and the shot plan", stages: ["creative", "storyboard"] },
  { id: "assets", label: "Assets", summary: "Pictures and sound for every scene", stages: ["scenes", "visuals", "audio"] },
  { id: "production", label: "Production", summary: "The edit, the render and its checks", stages: ["run", "produce"] },
  { id: "review", label: "Review", summary: "Your decision, or notes for a revision", stages: [] },
  { id: "publish", label: "Publish", summary: "The package, ready to hand off", stages: ["editable"] },
];

// Old ?step= values from links written before the seven-step journey.
const LEGACY_STEP: Record<string, StepId> = {
  Goal: "idea", Research: "research", "Creative direction": "direction", Media: "assets",
  Produce: "production", Review: "review", "Finished video": "publish",
};

export function parseStep(value: string | null): StepId | null {
  if (!value) return null;
  if (STEP_SHAPE.some((s) => s.id === value)) return value as StepId;
  return LEGACY_STEP[value] ?? null;
}

function stagesActive(runs: LatestRuns | undefined, stages: string[]): boolean {
  if (!runs) return false;
  return stages.some((s) => {
    const run = (runs as Record<string, unknown>)[s];
    return !!run && isActive(run as never);
  });
}

export interface ProductionProgress {
  steps: Step[];
  /** The step the creator is in: the first that is not done. */
  current: Step;
  /** True when any stage is in flight. */
  busy: boolean;
  /** Why research last failed, when it did - research is never silently skipped. */
  researchError: string | null;
}

export function deriveProgress(
  project: ProjectDetail | undefined,
  assets: ProjectAssets | undefined,
  status: StatusReport | undefined,
  runs: LatestRuns | undefined,
  findings?: FindingsArtifact | null,
): ProductionProgress {
  const researched = !!findings && findings.findings.length > 0;
  const approved = status?.verdict === "APPROVED" || project?.publish?.approved_by_human === true;
  const done: Record<StepId, boolean> = {
    idea: !!project,
    research: researched,
    direction: !!assets?.storyboard || !!assets?.visual_plan,
    assets: (assets?.images.length ?? 0) > 0 && !!assets?.audio,
    production: !!assets?.video && !!assets?.qc,
    review: approved,
    publish: approved && !!assets?.package && !!assets?.editing?.archive,
  };
  // Research is required for every production. One that was built without
  // it (an older production, or research that failed) is a hole the creator
  // must fill, shown as such - but it does not drag "where am I" back to the
  // start when later steps already exist.
  const researchStatus = project?.status ?? {};
  const researchFailed = !researched && (researchStatus.competitor_research === "FAILED"
    || researchStatus.subject_research === "FAILED");
  const researchMissing = !researched && (done.direction || done.production || researchFailed);

  const isDone = (id: StepId) => done[id] || (id === "research" && researchMissing && !researchFailed);
  const firstUnfinished = STEP_SHAPE.find((s) => !isDone(s.id)) ?? STEP_SHAPE[STEP_SHAPE.length - 1];
  const produceActive = !!runs?.produce && isActive(runs.produce);

  const steps: Step[] = STEP_SHAPE.map((shape) => {
    let state: StepState = done[shape.id] ? "done" : shape.id === "research" && researchMissing ? "blocked" : "todo";
    if (state !== "done" && (stagesActive(runs, shape.stages.filter((s) => s !== "produce")) || (produceActive && shape.id === firstUnfinished.id))) {
      state = "active";
    }
    // Research the gate says is missing is a hole, not a skip.
    if (shape.id === "research" && state !== "done" && (status?.blocking ?? []).some((b) => /research/i.test(b))) {
      state = "blocked";
    }
    // Only the step you are actually in can be "blocked" - a gate blocker
    // about audio does not mean Direction went wrong.
    if (shape.id === firstUnfinished.id && (status?.blocking.length ?? 0) > 0 && state === "todo") {
      state = "blocked";
    }
    return { ...shape, state };
  });

  return {
    steps,
    current: steps.find((s) => s.id === firstUnfinished.id)!,
    busy: produceActive || STEP_SHAPE.some((s) => stagesActive(runs, s.stages)),
    researchError: researchFailed ? (researchStatus.research_error ?? "Research could not be completed.") : null,
  };
}

/** The single most useful thing to do next, given where the project is. */
export interface NextAction {
  label: string;
  /** A stage trigger, when the next step is to run something. */
  stage?: "produce" | "research" | "creative" | "storyboard" | "scenes" | "audio" | "visuals" | "run";
  /** A step of this production to open, when the next move needs a person. */
  step?: StepId;
  /** Somewhere else to go. */
  to?: string;
  why: string;
}

export function nextAction(
  progress: ProductionProgress,
  status: StatusReport | undefined,
  videoId: string,
): NextAction | null {
  if (progress.busy) return null;

  if (status?.verdict === "READY_FOR_REVIEW") {
    return {
      label: "Review the film",
      step: "review",
      why: "Everything the studio can check has passed. The decision is yours.",
    };
  }

  if (progress.researchError) {
    return {
      label: "Fix research",
      step: "research",
      why: "Research failed, so production stopped there. See why, then run it again.",
    };
  }

  if (progress.current.id === "publish") {
    return { label: "Prepare the hand-off", step: "publish", why: "Approved. Package the edit for publishing." };
  }

  if ((status?.blocking.length ?? 0) > 0) {
    return {
      label: "See what's blocking",
      step: "review",
      why: `${status!.blocking.length} thing${status!.blocking.length === 1 ? "" : "s"} to settle before this can be approved.`,
    };
  }

  switch (progress.current.id) {
    case "idea":
    case "research":
    case "direction":
      return { label: "Produce", stage: "produce", why: "Research, direction, assets and the edit are built in order; finished work is reused." };
    case "assets":
      return { label: "Continue production", stage: "produce", why: "Each scene needs its pictures and the soundtrack before the edit." };
    case "production":
      return { label: "Assemble and render", stage: "produce", why: "Build the edit, render it and run the quality checks." };
    default:
      return { label: "Open the review", to: `/review?project=${videoId}`, why: "" };
  }
}
