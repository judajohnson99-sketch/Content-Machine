import { apiGet, apiPost } from "./client";
import type {
  AudioGradeClaim, ReviewDecision, ReviewDecisionKind, RevisionArea, RevisionResult, VisualGradeClaim,
} from "../types/review";
import type { StatusReport } from "../types/project";

export function listReviewDecisions(videoId: string): Promise<ReviewDecision[]> {
  return apiGet<ReviewDecision[]>(`/projects/${videoId}/review-decisions/`);
}

// reviewer is deliberately not a parameter here: the API sources it from
// the authenticated session (request.user), never the request body
// (architecture plan §5) - this function cannot even offer to send one.
export function recordReviewDecision(
  videoId: string,
  decision: ReviewDecisionKind,
  notes: string,
  expectedDigest: string,
): Promise<ReviewDecision> {
  return apiPost<ReviewDecision>(`/projects/${videoId}/review-decisions/`, {
    decision,
    notes,
    expected_digest: expectedDigest,
  });
}

// The human's production-grade claim for the visuals. Same rule: the
// reviewer is the session user, and the boolean is always sent explicitly -
// there is no call shape that "defaults" the claim to true.
export function recordVisualGrade(
  videoId: string,
  productionGrade: boolean,
  notes: string,
): Promise<VisualGradeClaim> {
  return apiPost<VisualGradeClaim>(`/projects/${videoId}/visual-grade/`, {
    production_grade: productionGrade,
    notes,
  });
}

// The human's verdict on the audio. Only a person can answer whether a
// synthesised track is music worth listening to, so this is the one route
// by which that answer reaches provenance - the reviewer is the session
// user, exactly as for the visual claim.
export function recordAudioGrade(
  videoId: string,
  productionGrade: boolean,
  notes: string,
): Promise<AudioGradeClaim> {
  return apiPost<AudioGradeClaim>(`/projects/${videoId}/audio-grade/`, {
    production_grade: productionGrade,
    notes,
  });
}

// Reject the current cut with notes and start the next one. The server
// records the rejection, keeps the rejected cut under revisions/, redoes
// only the named areas and starts Produce. `run` is null (with run_error
// saying why) when the project was busy - the revision is still recorded
// and Produce resumes it.
export function startRevision(
  videoId: string,
  feedback: string,
  areas: RevisionArea[],
  expectedDigest: string,
): Promise<RevisionResult> {
  return apiPost<RevisionResult>(`/projects/${videoId}/revisions/`, {
    feedback,
    areas,
    expected_digest: expectedDigest,
  });
}

// Re-derive the gate verdict from what is on disk now. Grants nothing; it is
// how a digest moved by a grade (or any edit) is refreshed without a render.
export function reevaluateGate(videoId: string): Promise<StatusReport> {
  return apiPost<StatusReport>(`/projects/${videoId}/gate/`, {});
}
