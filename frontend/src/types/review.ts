// Mirrors apps/review/serializers.py exactly - the API is the source of
// truth for these shapes.

export type ReviewDecisionKind = "approved" | "rejected";

export interface ReviewDecision {
  utc: string;
  reviewer: string;
  decision: ReviewDecisionKind;
  notes: string;
  gate_digest: string;
}

export interface VisualGradeClaim {
  utc: string;
  reviewer: string;
  notes: string;
  asset_count: number;
  production_grade: boolean;
}

export interface AudioGradeClaim {
  utc: string;
  reviewer: string;
  notes: string;
  production_grade: boolean;
}

export type RevisionArea = "research" | "direction" | "visuals" | "audio" | "edit";

export const REVISION_AREAS: { id: RevisionArea; label: string; hint: string }[] = [
  { id: "visuals", label: "Pictures", hint: "New imagery from a revised visual direction" },
  { id: "audio", label: "Sound", hint: "Re-compose the music and ambience" },
  { id: "edit", label: "Edit & pacing", hint: "New shot plan, motion and transitions" },
  { id: "direction", label: "Creative direction", hint: "Rethink the look and the plan" },
  { id: "research", label: "Research", hint: "Research the subject and competitors again" },
];

export interface RevisionResult {
  revision: import("./project").RevisionEntry;
  run: import("./pipeline").PipelineRun | null;
  run_error: string | null;
}
