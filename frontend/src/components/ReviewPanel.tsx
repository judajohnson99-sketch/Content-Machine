import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getProject, getProjectStatus } from "../api/projects";
import { fileUrl, getAssets } from "../api/assets";
import {
  listReviewDecisions, reevaluateGate, recordAudioGrade, recordReviewDecision, recordVisualGrade, startRevision,
} from "../api/review";
import { ApiError } from "../api/client";
import { StatusBadge } from "./StatusBadge";
import { DeliverablePanel } from "./DeliverablePanel";
import { StageActionButton } from "./StageActionButton";
import { QualityPanel } from "./QualityPanel";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { ErrorState, InlineSpinner } from "./ui/States";
import { ShieldIcon } from "./ui/icons";
import { formatDateTime } from "../lib/format";
import { REVISION_AREAS, type ReviewDecisionKind, type RevisionArea } from "../types/review";
import type { RevisionEntry } from "../types/project";
import styles from "./ReviewPanel.module.css";

interface Props {
  videoId: string;
}

// One project's review surface, in the order a reviewer needs it: the media
// itself, the QC and packaging evidence, the visual-grade claim, then the
// decision. Live verdict/blockers and the live gate_digest are relayed
// verbatim (never recomputed here - architecture plan §5/§8). A decision is
// only enabled once digest_state === "MATCHES" - the same staleness rule
// scripts.project.record_review_decision() enforces server-side, so a
// disabled button here always matches what the API would otherwise refuse.
export function ReviewPanel({ videoId }: Props) {
  const queryClient = useQueryClient();
  const [notes, setNotes] = useState("");
  const [revising, setRevising] = useState(false);
  const [notice, setNotice] = useState<{ kind: "conflict" | "error"; message: string } | null>(null);

  const projectQuery = useQuery({
    queryKey: ["project", videoId],
    queryFn: () => getProject(videoId),
  });
  const statusQuery = useQuery({
    queryKey: ["project-status", videoId],
    queryFn: () => getProjectStatus(videoId),
    refetchInterval: 10_000,
  });
  const historyQuery = useQuery({
    queryKey: ["review-decisions", videoId],
    queryFn: () => listReviewDecisions(videoId),
  });

  const mutation = useMutation({
    mutationFn: ({ decision, note }: { decision: ReviewDecisionKind; note?: string }) => {
      const digest = projectQuery.data?.status?.gate_digest;
      if (!digest) throw new Error("No gate_digest available for this project yet.");
      return recordReviewDecision(videoId, decision, note ?? notes, digest);
    },
    onSuccess: () => {
      setNotice(null);
      setNotes("");
      queryClient.invalidateQueries({ queryKey: ["review-decisions", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (error: unknown) => {
      if (error instanceof ApiError && error.status === 409) {
        setNotice({
          kind: "conflict",
          message:
            "Refused: " +
            error.message +
            " — refresh and, if needed, re-run the project so the gate is re-evaluated.",
        });
        queryClient.invalidateQueries({ queryKey: ["project", videoId] });
        queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
      } else {
        setNotice({
          kind: "error",
          message: error instanceof Error ? error.message : "Request failed.",
        });
      }
    },
  });

  const recheck = useMutation({
    mutationFn: () => reevaluateGate(videoId),
    onSuccess: () => {
      setNotice(null);
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
    },
  });

  // A verdict recorded against files that have since changed (a grade, a
  // re-run stage) would otherwise leave every decision disabled until the
  // reviewer found "Re-check". Re-evaluating grants nothing, so it happens
  // on its own, once per cut.
  const autoChecked = useRef<string | null>(null);
  const digestState = statusQuery.data?.digest_state;
  const verdict = statusQuery.data?.verdict;
  useEffect(() => {
    if (!digestState || digestState === "MATCHES" || verdict === "NOT_RENDERED") return;
    const key = `${videoId}:${projectQuery.data?.status?.gate_digest ?? "none"}`;
    if (autoChecked.current === key || recheck.isPending) return;
    autoChecked.current = key;
    recheck.mutate();
  }, [digestState, verdict, videoId, projectQuery.data?.status?.gate_digest, recheck]);

  if (projectQuery.isLoading || statusQuery.isLoading) return <InlineSpinner label="Loading review state…" />;
  if (projectQuery.isError) {
    return (
      <ErrorState
        title="Could not load this project"
        where="GET /api/v1/projects/{id}/"
        hint="No review decision was recorded. Reload to retry."
        detail={(projectQuery.error as Error).message}
      />
    );
  }
  if (statusQuery.isError) {
    return (
      <ErrorState
        title="Could not load the review gate's verdict"
        where="GET /api/v1/projects/{id}/status/"
        hint="Approval stays blocked until the gate can be read - an unknown verdict is never treated as a passing one."
        detail={(statusQuery.error as Error).message}
      />
    );
  }

  const status = statusQuery.data!;
  const project = projectQuery.data;
  const digestFresh = status.digest_state === "MATCHES";
  const decisionsDisabled = !digestFresh || mutation.isPending;
  let disabledReason: string | undefined;
  if (!digestFresh) {
    disabledReason =
      status.digest_state === "ABSENT"
        ? "This cut has no recorded gate verdict yet - re-check it before deciding."
        : "Something the gate reads changed since this verdict was recorded - re-check it before deciding.";
  }
  const approveBlocked = decisionsDisabled || status.blocking.length > 0;
  const revisions = project?.revisions ?? [];
  const approved = project?.publish?.approved_by_human === true;

  if (status.verdict === "NOT_RENDERED") {
    const pending = revisions[revisions.length - 1];
    const inProgress = pending && pending.state === "PENDING";
    const stopped = pending && pending.state === "FAILED";
    return (
      <div className={styles.panel}>
        <section className={styles.section}>
          <h3 className={styles.sectionTitle}>
            {inProgress ? `Revision ${pending.number} is being made` : stopped ? `Revision ${pending.number} stopped` : "Nothing to review yet"}
          </h3>
          <p className={styles.lede}>
            {inProgress
              ? `Redoing ${describeAreas(pending.areas)} from your notes; everything else is reused. The new cut comes back here for your decision.`
              : stopped
                ? "Something stopped the new cut before it was rendered. Your notes are kept - Produce picks the revision up where it stopped."
                : "Produce the film first - review starts once there is a cut to watch."}
          </p>
          {stopped && (
            <StageActionButton videoId={videoId} stage="produce" label={`Resume revision ${pending.number}`} size="md" />
          )}
        </section>
        <RevisionHistory revisions={revisions} videoId={videoId} />
      </div>
    );
  }

  return (
    <div className={styles.panel}>
      <section className={styles.section}>
        <h3 className={styles.sectionTitle}><span className={styles.stepNo}>1</span> Watch it</h3>
        <DeliverablePanel videoId={videoId} compact />
        <details className={styles.quality} open={status.quality?.verdict === "DEFECT" || status.quality?.verdict === "REVIEW"}>
          <summary>Perceptual quality evidence</summary>
          <QualityPanel videoId={videoId} assessedAt={status.quality?.generated_utc ?? null} />
        </details>
      </section>

      <div className={styles.grades}>
        <section className={styles.section}>
          <h3 className={styles.sectionTitle}><span className={styles.stepNo}>2</span> The pictures</h3>
          <VisualGradeControl videoId={videoId} />
        </section>
        <section className={styles.section}>
          <h3 className={styles.sectionTitle}><span className={styles.stepNo}>3</span> The sound</h3>
          <AudioGradeControl videoId={videoId} />
        </section>
      </div>

      <section className={`${styles.section} ${styles.decision}`}>
        <h3 className={styles.sectionTitle}><span className={styles.stepNo}>4</span> Your decision</h3>
        <div className={styles.verdictRow}>
          {approved ? <StatusBadge status="APPROVED" /> : <StatusBadge status={status.verdict} />}
          {status.stale && <span className={styles.staleNote}>recorded as {status.recorded}</span>}
          {digestFresh && <span className={styles.digestOk}>checked against the current files</span>}
        </div>

        {!digestFresh && (
          <div className={styles.recheck}>
            <span>{disabledReason}</span>
            <Button size="sm" onClick={() => recheck.mutate()} disabled={recheck.isPending}>
              {recheck.isPending ? "Re-checking…" : "Re-check now"}
            </Button>
            {recheck.isError && <span className={styles.noticeError}>{(recheck.error as Error).message}</span>}
          </div>
        )}

        {status.blocking.length > 0 && (
          <ul className={styles.blockingList}>
            {status.blocking.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}

        {!revising ? (
          <>
            <textarea
              className={styles.notes}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Notes for the record (optional)"
              rows={2}
              aria-label="Review notes"
            />
            <div className={styles.actions} title={disabledReason}>
              <Button
                variant="primary"
                onClick={() => mutation.mutate({ decision: "approved" })}
                disabled={approveBlocked}
                title={status.blocking.length > 0 ? "Settle what's listed above before approving" : disabledReason}
              >
                Approve
              </Button>
              <Button variant="secondary" onClick={() => setRevising(true)} disabled={decisionsDisabled}
                      title="Reject this cut and have a better one made from your notes">
                Reject &amp; revise
              </Button>
            </div>
            <p className={styles.decisionHint}>
              Rejecting never leaves the film stuck: your notes start a new cut that comes back here for approval.
            </p>
          </>
        ) : (
          <RevisionForm
            videoId={videoId}
            digest={project?.status?.gate_digest ?? null}
            disabled={decisionsDisabled}
            onRejectOnly={(feedback) => {
              setRevising(false);
              mutation.mutate({ decision: "rejected", note: feedback });
            }}
            onCancel={() => setRevising(false)}
            onStarted={() => {
              setRevising(false);
              for (const key of ["review-decisions", "project", "project-status", "project-assets", "pipeline-runs"]) {
                queryClient.invalidateQueries({ queryKey: [key, videoId] });
              }
              queryClient.invalidateQueries({ queryKey: ["projects"] });
            }}
          />
        )}

        {notice && (
          <p role="alert" className={notice.kind === "conflict" ? styles.noticeConflict : styles.noticeError}>
            {notice.message}
          </p>
        )}
      </section>

      <RevisionHistory revisions={revisions} videoId={videoId} />

      <section className={styles.section}>
        <h3 className={styles.historyTitle}>Decision history</h3>
        {historyQuery.isLoading && <InlineSpinner label="Loading…" />}
        {historyQuery.isError && (
          <ErrorState
            title="Could not load decision history"
            where="GET /api/v1/projects/{id}/review/"
            hint="Past decisions are still recorded; only this view failed."
            detail={(historyQuery.error as Error).message}
            compact
          />
        )}
        {historyQuery.data && historyQuery.data.length === 0 && (
          <p className={styles.emptyHistory}>No decisions recorded yet.</p>
        )}
        {historyQuery.data && historyQuery.data.length > 0 && (
          <ul className={styles.historyList}>
            {[...historyQuery.data].reverse().map((entry, i) => (
              <li key={`${entry.utc}-${i}`} className={styles.historyItem}>
                <Badge tone={entry.decision === "approved" ? "success" : "danger"}>{entry.decision}</Badge>
                <span>
                  by {entry.reviewer} <span className={styles.historyMeta}>at {formatDateTime(entry.utc)}</span>
                </span>
                {entry.notes && <span className={styles.historyNotes}>“{entry.notes}”</span>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

// "Not yet - here is what to change." The feedback goes to the creative
// stages verbatim; the areas say what the next pass redoes. Everything not
// named is reused, so a note about the music does not cost new pictures.
function RevisionForm({
  videoId, digest, disabled, onCancel, onStarted, onRejectOnly,
}: {
  videoId: string;
  digest: string | null;
  disabled: boolean;
  onCancel: () => void;
  onStarted: () => void;
  /** Record the rejection with these notes and start nothing. */
  onRejectOnly: (feedback: string) => void;
}) {
  const queryClient = useQueryClient();
  const [feedback, setFeedback] = useState("");
  const [areas, setAreas] = useState<RevisionArea[]>([]);
  const [error, setError] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: () => {
      if (!digest) throw new Error("This cut has no recorded gate verdict yet - re-check it first.");
      return startRevision(videoId, feedback.trim(), areas, digest);
    },
    onSuccess: (result) => {
      if (result.run_error) setError(`Revision recorded, but it could not start yet: ${result.run_error}. Use Produce to resume it.`);
      onStarted();
    },
    onError: (e: unknown) => {
      setError(e instanceof Error ? e.message : "Could not start the revision.");
      // The rejection may have been recorded even if starting the run was
      // not: show the production as it now is.
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
    },
  });
  const toggle = (id: RevisionArea) =>
    setAreas((current) => (current.includes(id) ? current.filter((a) => a !== id) : [...current, id]));
  const ready = feedback.trim().length > 3;

  return (
    <form
      className={styles.revisionForm}
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        start.mutate();
      }}
    >
      <label className={styles.revisionLabel} htmlFor="revision-feedback">What should change?</label>
      <textarea
        id="revision-feedback"
        className={styles.notes}
        value={feedback}
        onChange={(e) => setFeedback(e.target.value)}
        placeholder="e.g. The rain is too loud against the pads, and the colours feel harsh after the first ten minutes - warmer, darker, slower."
        rows={4}
        required
        autoFocus
      />
      <fieldset className={styles.areas}>
        <legend className={styles.revisionLabel}>
          Redo <span className={styles.optional}>- optional; leave it to Content Machine and it decides from your notes</span>
        </legend>
        {REVISION_AREAS.map((area) => (
          <button
            key={area.id}
            type="button"
            className={`${styles.area} ${areas.includes(area.id) ? styles.areaOn : ""}`}
            aria-pressed={areas.includes(area.id)}
            onClick={() => toggle(area.id)}
          >
            <span className={styles.areaName}>{area.label}</span>
            <span className={styles.areaHint}>{area.hint}</span>
          </button>
        ))}
      </fieldset>
      <p className={styles.revisionNote}>
        This cut is kept under the revision history. Anything you don't tick is reused, and the new cut comes back here for review.
      </p>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || disabled || start.isPending}>
          {start.isPending ? "Starting revision…" : areas.length ? "Reject & make a new cut" : "Reject & let Content Machine revise"}
        </Button>
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
        <button
          type="button"
          className={styles.rejectOnly}
          onClick={() => onRejectOnly(feedback.trim())}
          disabled={disabled || start.isPending}
          title="Record the rejection and stop here; you can still delete or archive the production"
        >
          Reject without a new cut
        </button>
      </div>
      {error && <p role="alert" className={styles.noticeError}>{error}</p>}
    </form>
  );
}

function describeAreas(areas: string[]): string {
  return areas.map((a) => (REVISION_AREAS.find((x) => x.id === a)?.label ?? a).toLowerCase()).join(", ");
}

function RevisionHistory({ revisions, videoId }: { revisions: RevisionEntry[]; videoId: string }) {
  if (revisions.length === 0) return null;
  return (
    <section className={styles.section}>
      <h3 className={styles.historyTitle}>Revisions</h3>
      <ol className={styles.revisionList}>
        {[...revisions].reverse().map((r) => (
          <li key={r.number} className={styles.revisionItem}>
            <span className={styles.revisionNo}>{r.number}</span>
            <div className={styles.revisionBody}>
              <div className={styles.revisionMeta}>
                <Badge tone={r.state === "RENDERED" ? "success" : r.state === "FAILED" ? "danger" : "accent"}>
                  {r.state === "RENDERED" ? "new cut ready" : r.state === "FAILED" ? "stopped" : "in progress"}
                </Badge>
                <span>{r.reviewer} · {formatDateTime(r.utc)}</span>
              </div>
              <p className={styles.historyNotes}>“{r.feedback}”</p>
              <p className={styles.revisionAreas}>
                Redo: {describeAreas(r.areas)}
                {r.areas_inferred && <span className={styles.inferred}> (chosen from your notes)</span>}
                {r.invalidated.includes(`output/${videoId}.mp4`) && r.archived_to && (
                  <>
                    {" · "}
                    <a href={fileUrl(videoId, `${r.archived_to}/output/${videoId}.mp4`)} target="_blank" rel="noreferrer">
                      watch the cut it replaced
                    </a>
                  </>
                )}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

// The human's verdict on the audio. Nothing here can judge whether a
// synthesised track is music somebody would leave on for four hours, so
// where the routing says the chosen source cannot be production-grade
// (creative.route_audio), the gate holds review until a person says. Where
// the source *is* the product - a brown-noise bed for a sleep video - no
// claim is asked for, because demanding a ceremonial one teaches people to
// click through it.
function AudioGradeControl({ videoId }: { videoId: string }) {
  const queryClient = useQueryClient();
  const [confirmed, setConfirmed] = useState(false);
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<string | null>(null);
  const assets = useQuery({ queryKey: ["project-assets", videoId], queryFn: () => getAssets(videoId) });
  const prov = assets.data?.audio_provenance;
  const grade = prov?.production_grade ?? null;
  const hasAudio = Boolean(assets.data?.audio);

  const claim = useMutation({
    mutationFn: (value: boolean) => recordAudioGrade(videoId, value, notes),
    onSuccess: () => {
      setError(null);
      setConfirmed(false);
      setNotes("");
      queryClient.invalidateQueries({ queryKey: ["project-assets", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (e: unknown) => setError(e instanceof Error ? e.message : "Request failed."),
  });

  if (assets.isLoading) return <InlineSpinner label="Loading audio provenance…" />;
  if (!hasAudio) return <p className={styles.gradeHint}>No audio track has been composed yet.</p>;

  const capable = prov?.production_grade_capable ?? null;
  const verdictNeeded = capable === false;

  return (
    <div className={styles.grade} data-testid="audio-grade">
      <div className={styles.gradeHead}>
        <span className={styles.gradeIcon}><ShieldIcon width={16} height={16} /></span>
        <div className={styles.gradeText}>
          <span className={styles.gradeState}>
            {grade === true && <Badge tone="success">audio passed · {prov?.graded_by ?? "a human"}</Badge>}
            {grade === false && <Badge tone="danger">audio rejected</Badge>}
            {grade === null && verdictNeeded && <Badge tone="warning">needs a listen</Badge>}
            {grade === null && !verdictNeeded && <Badge tone="neutral">no verdict required</Badge>}
          </span>
          <span className={styles.gradeHint}>
            {prov?.kind ? `${prov.kind} from ${prov.source ?? "an unrecorded source"}. ` : ""}
            {prov?.kind_reasoning ? `${prov.kind_reasoning}. ` : ""}
            {grade === false
              ? prov?.grade_notes || "Recorded as not production-grade; review is blocked until the audio is replaced."
              : verdictNeeded
                ? "This source cannot establish that its output is good — only listening can, so review stays closed until you record a verdict."
                : prov?.chosen_detail ?? ""}
          </span>
        </div>
      </div>
      {(prov?.considered?.length ?? 0) > 0 && (
        <ul className={styles.blockingList} data-testid="audio-sources">
          {prov!.considered.map((option) => (
            <li key={option.source}>
              <strong>{option.source}</strong>
              {option.available ? " · used" : " · unavailable"}
              {option.cost ? ` · ${option.cost}` : ""}
              {option.detail ? ` — ${option.detail}` : ""}
            </li>
          ))}
        </ul>
      )}
      {(verdictNeeded || grade !== null) && (
        <div className={styles.gradeForm}>
          {grade !== true && (
            <label className={styles.gradeConfirm}>
              <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              I have listened to this track and it is pleasant enough to publish
            </label>
          )}
          <input
            className={styles.gradeNotes}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Notes for the verdict (optional)"
            aria-label="Audio grade notes"
          />
          <div className={styles.gradeActions}>
            {grade !== true && (
              <Button
                variant="success"
                size="sm"
                disabled={!confirmed || claim.isPending}
                onClick={() => claim.mutate(true)}
                title={!confirmed ? "Confirm you listened first" : undefined}
              >
                Audio is publishable
              </Button>
            )}
            {grade !== false && (
              <Button variant="ghost" size="sm" disabled={claim.isPending} onClick={() => claim.mutate(false)}>
                {grade === true ? "Withdraw verdict" : "Audio is not publishable"}
              </Button>
            )}
          </div>
        </div>
      )}
      {error && <p role="alert" className={styles.noticeError}>{error}</p>}
    </div>
  );
}

// The human's production-grade claim. Deliberately two steps (a checkbox
// confirming the images were inspected, then the button) so it can never be
// granted by a slip - and the negative is one click, because refusing is
// always safe. The API sources the reviewer from the session; this control
// only ever sends the boolean and the notes.
function VisualGradeControl({ videoId }: { videoId: string }) {
  const queryClient = useQueryClient();
  const [confirmed, setConfirmed] = useState(false);
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<string | null>(null);
  const assets = useQuery({ queryKey: ["project-assets", videoId], queryFn: () => getAssets(videoId) });
  const prov = assets.data?.images_provenance;
  const grade = prov?.production_grade ?? null;

  const claim = useMutation({
    mutationFn: (value: boolean) => recordVisualGrade(videoId, value, notes),
    onSuccess: () => {
      setError(null);
      setConfirmed(false);
      setNotes("");
      queryClient.invalidateQueries({ queryKey: ["project-assets", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (e: unknown) => setError(e instanceof Error ? e.message : "Request failed."),
  });

  if (assets.isLoading) return <InlineSpinner label="Loading provenance…" />;
  const imageCount = assets.data?.images.length ?? 0;

  return (
    <div className={styles.grade} data-testid="visual-grade">
      <div className={styles.gradeHead}>
        <span className={styles.gradeIcon}><ShieldIcon width={16} height={16} /></span>
        <div className={styles.gradeText}>
          <span className={styles.gradeState}>
            {grade === true && <Badge tone="success">production-grade · claimed by {prov?.production_grade_claim?.reviewer ?? "a human"}</Badge>}
            {grade === false && <Badge tone="danger">not production-grade</Badge>}
            {grade === null && <Badge tone="warning">no claim recorded</Badge>}
          </span>
          <span className={styles.gradeHint}>
            {prov?.provider ? `${imageCount} image${imageCount === 1 ? "" : "s"} via ${prov.provider}. ` : ""}
            {grade === null
              ? "The gate stays closed until a person states whether these visuals are publishable. A machine only ever records the negative."
              : grade === false
                ? prov?.notes ?? "Recorded as placeholder or abstract imagery; review is blocked until real imagery replaces it."
                : `Recorded ${prov?.production_grade_claim?.utc ? formatDateTime(prov.production_grade_claim.utc) : "before claims were timestamped (CLI flag)"}${prov?.production_grade_claim?.notes ? ` — “${prov.production_grade_claim.notes}”` : ""}`}
          </span>
        </div>
      </div>
      {grade !== true && (
        <div className={styles.gradeForm}>
          <label className={styles.gradeConfirm}>
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} disabled={imageCount === 0} />
            I have inspected every image at full size and they are publishable as depicted imagery
          </label>
          <input
            className={styles.gradeNotes}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Notes for the claim (optional)"
            aria-label="Visual grade notes"
          />
          <div className={styles.gradeActions}>
            <Button
              variant="success"
              size="sm"
              disabled={!confirmed || claim.isPending || imageCount === 0}
              onClick={() => claim.mutate(true)}
              title={imageCount === 0 ? "No images to claim" : !confirmed ? "Confirm the inspection first" : undefined}
            >
              Mark production-grade
            </Button>
            {grade !== false && (
              <Button variant="ghost" size="sm" disabled={claim.isPending} onClick={() => claim.mutate(false)}>
                Mark not production-grade
              </Button>
            )}
          </div>
        </div>
      )}
      {grade === true && (
        <div className={styles.gradeActions}>
          <Button variant="ghost" size="sm" disabled={claim.isPending} onClick={() => claim.mutate(false)}>
            Withdraw claim
          </Button>
        </div>
      )}
      {error && <p role="alert" className={styles.noticeError}>{error}</p>}
    </div>
  );
}
