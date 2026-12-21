import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { setArchived } from "../api/projects";
import { DeleteProduction } from "./DeleteProduction";
import type { ProjectAssets } from "../types/assets";
import type { ProjectDetail, StatusReport } from "../types/project";
import { nextAction, type ProductionProgress, type Step, type StepId } from "../lib/projectPhase";
import { fileUrl } from "../api/assets";
import { ProductionStateBadge } from "./StatusBadge";
import { StageActionButton } from "./StageActionButton";
import { Button } from "./ui/Button";
import { ArchiveIcon, ArrowLeftIcon, CheckIcon, FilmIcon } from "./ui/icons";
import styles from "./ProductionHeader.module.css";

/**
 * The top of a production: what am I making, where am I in it, and what
 * should I do next - before any pipeline vocabulary appears. The journey
 * underneath is also the navigation between the production's steps.
 * Everything technical (stage names, the raw verdict, the project id) stays
 * one disclosure away.
 */
export function ProductionHeader({
  videoId,
  project,
  assets,
  status,
  progress,
  step,
  onStep,
}: {
  videoId: string;
  project: ProjectDetail | undefined;
  assets: ProjectAssets | undefined;
  status: StatusReport | undefined;
  progress: ProductionProgress;
  step: StepId;
  onStep: (step: StepId) => void;
}) {
  const queryClient = useQueryClient();
  const next = nextAction(progress, status, videoId);
  const archived = !!project?.archived;
  const archive = useMutation({
    mutationFn: () => setArchived(videoId, !archived),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
  const still = assets?.thumbnails[0] ?? assets?.images[0] ?? null;
  const niche = project?.experiment?.niche?.replace(/_/g, " ");
  // One number, from the server's one runtime rule (scripts.project.runtime):
  // the timeline when a shot plan exists, the target until then. This used to
  // be a three-deep ?? chain over the storyboard, the audio track and
  // metadata, which is how a header and a title came to disagree.
  const durationSeconds = status?.runtime_seconds ?? null;
  const revision = project?.revisions?.length ?? 0;
  // One status, from one state machine. "Working" is a state in it, so a run
  // in flight is not a second, competing badge.
  const state = progress.busy ? "WORKING" : status?.state;
  const stateReason = progress.busy
    ? "a stage is running on this production now"
    : status?.state_reason;

  return (
    <section className={styles.header} aria-label="Production overview">
      <div className={styles.backdrop} aria-hidden="true">
        {still && <img src={fileUrl(videoId, still.path)} alt="" />}
      </div>

      <div className={styles.top}>
        <Link to="/" className={styles.back}>
          <ArrowLeftIcon width={14} height={14} /> Studio
        </Link>
        <div className={styles.manage}>
          {archived && <span className={styles.archivedTag}>Archived</span>}
          <Button
            variant="ghost"
            size="sm"
            onClick={() => archive.mutate()}
            disabled={archive.isPending}
            title={archived ? "Bring it back to the Studio" : "Hide it from the Studio without deleting anything"}
          >
            <ArchiveIcon width={15} height={15} /> {archived ? "Restore" : "Archive"}
          </Button>
          <DeleteProduction
            videoId={videoId}
            title={project?.selected_title}
            disabled={progress.busy}
            disabledReason="Wait for the current run to finish, then delete."
          />
        </div>
      </div>

      <div className={styles.main}>
        <div className={styles.still}>
          {still ? (
            <img className={styles.stillImage} src={fileUrl(videoId, still.path)} alt="" loading="lazy" />
          ) : (
            <div className={styles.stillEmpty}>
              <FilmIcon width={22} height={22} />
            </div>
          )}
        </div>

        <div className={styles.identity}>
          <p className={styles.eyebrow}>
            {niche ? niche : "Production"}
            {revision > 0 && <span className={styles.revision}>Revision {revision}</span>}
          </p>
          <h1 className={styles.title}>{project?.selected_title || videoId}</h1>
          <p className={styles.facts}>
            {state ? <ProductionStateBadge state={state} /> : null}
            {durationSeconds ? (
              <span title={`runtime from the ${status?.runtime_source ?? "timeline"}`}>
                {formatMinutes(durationSeconds)}
              </span>
            ) : null}
            {assets?.storyboard ? <span>{assets.storyboard.scene_count} shots</span> : null}
            {assets?.images.length ? <span>{assets.images.length} images</span> : null}
          </p>
          {stateReason && <p className={styles.stateReason}>{stateReason}</p>}
        </div>

        <div className={styles.next}>
          {progress.busy ? (
            <span className={styles.busy}>
              <span className={styles.busyDot} aria-hidden="true" /> Working on it…
            </span>
          ) : next ? (
            <>
              {next.stage ? (
                <StageActionButton videoId={videoId} stage={next.stage} label={next.label} />
              ) : next.step ? (
                <Button variant="primary" size="lg" onClick={() => onStep(next.step!)}>
                  {next.label}
                </Button>
              ) : (
                <Link to={next.to!}>
                  <Button variant="primary" size="lg">{next.label}</Button>
                </Link>
              )}
              {next.why && <span className={styles.why}>{next.why}</span>}
            </>
          ) : null}
        </div>
      </div>

      <nav className={styles.journey} aria-label="Production steps">
        <ol className={styles.track}>
          {progress.steps.map((s, i) => (
            <JourneyStep key={s.id} step={s} index={i} selected={step === s.id} onSelect={() => onStep(s.id)} />
          ))}
        </ol>
      </nav>

      <details className={styles.technical}>
        <summary>Technical details</summary>
        <div className={styles.technicalBody}>
          <span>{videoId}</span>
          {project?.experiment?.concept_id && <span>concept: {project.experiment.concept_id}</span>}
          {status?.state && <span>state: {status.state}</span>}
          {status && <span>gate verdict: {status.verdict}</span>}
          {status?.runtime_seconds != null && (
            <span>runtime: {status.runtime_seconds}s from {status.runtime_source}</span>
          )}
          {status?.stale && <span>recorded: {status.recorded} (stale)</span>}
          {status?.digest_state && <span>digest: {status.digest_state}</span>}
        </div>
      </details>
    </section>
  );
}

const STATE_LABEL: Record<Step["state"], string> = {
  done: "done",
  active: "in progress",
  blocked: "needs you",
  todo: "",
};

function JourneyStep({ step, index, selected, onSelect }: { step: Step; index: number; selected: boolean; onSelect: () => void }) {
  return (
    <li className={`${styles.step} ${styles[`step_${step.state}`]} ${selected ? styles.stepSelected : ""}`}>
      <button
        type="button"
        className={styles.stepButton}
        onClick={onSelect}
        aria-current={selected ? "step" : undefined}
        title={step.summary}
      >
        <span className={styles.stepMark} aria-hidden="true">
          {step.state === "done" ? <CheckIcon width={12} height={12} /> : index + 1}
        </span>
        <span className={styles.stepText}>
          <span className={styles.stepLabel}>{step.label}</span>
          <span className={styles.stepState}>{STATE_LABEL[step.state] || " "}</span>
        </span>
      </button>
    </li>
  );
}

function formatMinutes(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)}s`;
  const minutes = seconds / 60;
  if (minutes < 60) return `${minutes.toFixed(minutes < 10 ? 1 : 0)} min`;
  return `${(minutes / 60).toFixed(1)} h`;
}
