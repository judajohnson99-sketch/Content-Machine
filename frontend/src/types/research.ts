// Mirrors scripts/research.py's brief/finding shapes exactly (BRIEF_FIELDS,
// FINDING_TOPICS, FINDING_KINDS) - the domain layer is the source of truth
// for what these mean; this file only declares them on the TS side.

export type SeedReferenceType = "channel" | "video";

export interface SeedReference {
  type: SeedReferenceType;
  value: string;
}

export interface ResearchBrief {
  video_id: string;
  niche: string;
  creative_intent: string | null;
  likes: string[];
  dislikes: string[];
  seed_references: SeedReference[];
  notes: string | null;
  updated_utc: string;
}

export type FindingTopic =
  | "concept" | "visuals" | "audio" | "pacing" | "titles" | "thumbnails"
  | "audience" | "editing" | "duration" | "presentation" | "business";

export type FindingKind = "observation" | "interpretation" | "hypothesis";

export interface Finding {
  finding_id: string;
  kind: FindingKind;
  topic: FindingTopic;
  statement: string;
  source_url: string | null;
  source_title: string | null;
  confidence: "VERIFIED" | "INFERRED" | "UNVERIFIED";
  derived_utc: string;
  /** Set when this answers a question the creator asked on demand. */
  question?: string;
}

export interface ResearchQuestion {
  question: string;
  asked_utc: string;
  provider: string;
  findings: number;
}

export interface FindingsArtifact {
  video_id: string;
  brief_niche: string | null;
  provider: string;
  researched_utc: string;
  findings: Finding[];
  /** No web or YouTube source answered: background reference only. */
  reference_only?: boolean;
  topics_uncovered?: string[];
  topics_covered?: string[];
  /** Questions asked on demand, oldest first (scripts.research.research_question). */
  questions?: ResearchQuestion[];
}


// GET /projects/{id}/research/influence/ - what sourced research changed
// about this production. `decisions` is every directive the findings
// produced, with the finding ids and URLs behind it; `applied` is what the
// build actually used, which is deliberately the smaller set.
export interface ResearchDecision {
  parameter: string;
  value: unknown;
  rationale: string;
  evidence_finding_ids: string[];
  source_urls: string[];
  confidence: "VERIFIED" | "INFERRED" | "UNVERIFIED" | "OPERATOR";
  /** "style": set by the creative style's pacing/editing, not by a finding. */
  origin?: "style";
}

export interface ResearchInfluence {
  video_id: string;
  recorded_utc: string | null;
  researched?: boolean;
  findings_researched_utc: string | null;
  decisions: ResearchDecision[];
  applied: Record<string, unknown>;
  /** Every directive the build did not take, each with the reason it did
   *  not (scripts.project._unapplied_reason). A reason is mandatory: a
   *  finding dropped silently is indistinguishable from one never made. */
  suggested_not_applied: UnappliedDirective[];
  scene_count: number | null;
  timeline_seconds: number | null;
}

export interface UnappliedDirective {
  parameter: string;
  value: unknown;
  reason: string;
}

// scripts/creative_profile.py: niche, format and creative style.
export type Pacing = "slow" | "moderate" | "brisk";
export type Editing = "dissolves" | "cuts" | "mixed";

export interface CreativeStyle {
  visual: string;
  audio: string;
  tone: string;
  pacing: Pacing;
  editing: Editing;
}

export interface CreativeProfile {
  niche: string;
  format: string;
  audience: string;
  /** What a viewer would type into YouTube to find videos like this. */
  search: string[];
  /** True when the script states real-world facts; `subject` is what they are researched about. */
  factual: boolean;
  subject: string;
  style: CreativeStyle;
  structure: string | null;
  narration: "narrated" | "silent" | null;
  /** Where it came from: the goal, the catalogue, the production's own details, or nowhere yet. */
  origin: "goal" | "catalogue" | "project" | "none";
  edited_fields: string[];
  edited_utc: string | null;
  concept_id: string | null;
  shared_concept: boolean;
  /** What the next Produce redoes because the profile changed. */
  pending: { changed: string[]; force_research: boolean; force_creative: boolean; utc: string } | null;
}

export interface ProfileChanges {
  niche?: string;
  format?: string;
  audience?: string;
  search?: string[];
  subject?: string;
  style?: Partial<CreativeStyle>;
}

// scripts/youtube_intel.py: what competing videos measurably do.
export type EvidenceBasis = "measured" | "metadata" | "inferred";

export interface IntelPattern {
  topic: string;
  basis: EvidenceBasis;
  statement: string;
  evidence_urls: string[];
}

export interface ThumbnailMeasure {
  brightness: number;
  contrast: number;
  saturation: number;
  centre_emphasis: number;
  dominant_hues: string[];
  temperature: "warm" | "cool" | "neutral";
  average_colour: string;
}

export interface IntelVideo {
  video_id: string;
  url: string;
  title: string;
  channel_title: string;
  published_utc: string | null;
  age_days: number | null;
  duration_seconds: number;
  views: number | null;
  likes: number | null;
  comments: number | null;
  views_per_day: number | null;
  engagement_rate: number | null;
  channel_subscribers: number | null;
  outlier_ratio: number | null;
  thumbnail_url: string | null;
  thumbnail: ThumbnailMeasure | null;
  found_by: string[];
}

export interface IntelReference {
  url: string;
  kind: "video" | "channel";
  analyzed_utc: string;
  videos: IntelVideo[];
  patterns: IntelPattern[];
}

export interface CompetitorIntel {
  video_id: string;
  niche: string | null;
  analyzed_utc?: string;
  queries?: Record<string, string>;
  videos: IntelVideo[];
  patterns: IntelPattern[];
  opportunities: IntelPattern[];
  references?: IntelReference[];
  audience?: { comments_read: number; videos: number } | null;
  thumbnails_measured?: number;
  compared?: "long-form" | "shorts" | "all";
  shorts_in_results?: number;
}
