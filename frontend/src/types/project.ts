// Mirrors apps/projects/serializers.py exactly - the API is the source of
// truth for these shapes, this is just the TS-side declaration of it.
import type { QualitySummary } from "./quality";

export interface ProjectSummary {
  video_id: string;
  selected_title: string | null;
  concept_id: string | null;
  niche: string | null;
  overall_status: string;
  created_utc: string | null;
  archived?: boolean;
  /** A project-relative still (thumbnail, scene image or staged media), or
   *  null when the production has produced no picture yet. */
  preview_image?: string | null;
  /** The most recent human review decision was approval. */
  approved?: boolean;
  /** The revision this production is on (0 = the original cut). */
  revision?: number;
  /** The one runtime (scripts.project.runtime()), and its provenance. */
  runtime_seconds?: number | null;
  runtime_source?: "timeline" | "target" | "unknown";
}

export interface StatusReport {
  video_id: string;
  recorded: string;
  verdict: string;
  blocking: string[];
  stale: boolean | null;
  digest_state: string | null;
  quality: QualitySummary | null;
  /** The one state a production is in (scripts.project.PRODUCTION_STATES),
   *  recomputed server-side on every read. This is the only status any
   *  primary surface shows; `verdict` is the gate's narrower answer behind
   *  it and `status.*` are the per-stage details. */
  state?: ProductionState;
  /** One line saying why it is in that state. */
  state_reason?: string;
  /** The runtime, from the timeline when a shot plan exists
   *  (scripts.project.runtime()). The one number titles, headers and stats
   *  read - never video_spec, metadata.target or a length typed in prose. */
  runtime_seconds?: number | null;
  runtime_source?: "timeline" | "target" | "unknown";
}

/** scripts.project.PRODUCTION_STATES, in the same precedence order. */
export type ProductionState =
  | "WORKING" | "APPROVED" | "REVISING" | "NEEDS_ATTENTION"
  | "READY_FOR_REVIEW" | "WAITING_FOR_WORKER" | "FAILED" | "DRAFT";

// GET /projects/{id}/ returns metadata.json verbatim - there is no fixed
// serializer contract for it (architecture plan §12), so only the fields
// the Workspace header actually displays are declared; everything else is
// read, never re-derived, straight off this object.
export interface ProjectDetail {
  video_id: string;
  selected_title: string | null;
  duration_seconds?: number | null;
  experiment?: {
    concept_id?: string | null;
    niche?: string | null;
    // Set on productions derived from a goal: what the operator asked for,
    // and whether what exists right now is only an excerpt of it.
    goal_text?: string | null;
    full_length_seconds?: number | null;
    is_excerpt?: boolean | null;
  } | null;
  // gate_digest is the last-recorded fingerprint of what a verdict was
  // computed from (scripts/project.py's gate_digest()) - the Review Center
  // sends it back verbatim as expected_digest; it is never recomputed or
  // guessed client-side (architecture plan §5/§8).
  // The other keys are per-stage outcomes scripts.project records as
  // it goes (render, audio, visuals, scenes, storyboard, subject_research…).
  status?: ({ overall?: string; gate_digest?: string | null } & Record<string, string | null | undefined>) | null;
  publish?: { approved_by_human?: boolean } | null;
  revisions?: RevisionEntry[];
  /** Set by scripts.project.set_archived: who hid it, when and why. */
  archived?: { at: string; by: string; reason: string } | null;
}

// One round of "not yet - here is what to change". Written by
// scripts.project.start_revision(); the feedback is the reviewer's words,
// verbatim, and `areas` is what they asked to be redone.
export interface RevisionEntry {
  number: number;
  utc: string;
  reviewer: string;
  feedback: string;
  areas: string[];
  /** True when the reviewer named no areas and the studio read them from the feedback. */
  areas_inferred?: boolean;
  invalidated: string[];
  archived_to: string | null;
  state?: string;
  finished_utc?: string;
}

// scripts.project.deletion_plan, relayed verbatim by GET .../deletion/.
export interface DeletionPlan {
  video_id: string;
  title: string | null;
  deletable: boolean;
  refusals: string[];
  remove: string[];
  keep: { path: string; why: string }[];
  cancel_jobs: string[];
}

export type PictureSourceMode = "automatic" | "generated" | "library" | "procedural";
export type PictureSource = "library" | "comfyui" | "comfyui_queued" | "abstract" | "blocked";

// scripts.project.asset_sourcing: the stored choice, what the next produce
// would do with it, and which sources exist on this host right now.
export interface AssetSourcing {
  video_id: string;
  mode: PictureSourceMode;
  pictures: { source: PictureSource; require_depicted: boolean; reason: string };
  last_decision: { source: PictureSource; reason: string; utc: string } | null;
  procedural_acceptable: boolean;
  sound: Record<"music" | "ambience" | "sfx", "library" | "generated">;
  providers: {
    comfyui: { available: boolean; enrolled: boolean; state: string; detail: string };
    licensed: { available: boolean; provider: string; detail: string };
    library: { available: boolean; images: number; audio: number };
  };
}
