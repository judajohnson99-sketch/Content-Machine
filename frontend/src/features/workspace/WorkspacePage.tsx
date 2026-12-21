import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getProject, getProjectStatus } from "../../api/projects";
import { listRuns } from "../../api/pipeline";
import { getAssets } from "../../api/assets";
import { getResearchFindings } from "../../api/research";
import { listProjectGpuJobs } from "../../api/system";
import { StatusBadge } from "../../components/StatusBadge";
import { StageActionButton } from "../../components/StageActionButton";
import { PipelineStageGraph } from "../../components/PipelineStageGraph";
import { DeliverablePanel } from "../../components/DeliverablePanel";
import { AssetsPanel } from "../../components/AssetsPanel";
import { AssetSourcingPanel } from "../../components/AssetSourcingPanel";
import { SceneSourcingPanel } from "../../components/SceneSourcingPanel";
import { ReviewPanel } from "../../components/ReviewPanel";
import { ResearchPanel } from "../../components/ResearchPanel";
import { ResearchDock } from "../../components/ResearchDock";
import { ResearchInfluencePanel } from "../../components/ResearchInfluencePanel";
import { CreativeProfilePanel } from "../../components/CreativeProfilePanel";
import { CompetitorIntelPanel } from "../../components/CompetitorIntelPanel";
import { getSourcing } from "../../api/projects";
import { GpuJobsPanel } from "../../components/GpuJobsPanel";
import { ProductionHeader } from "../../components/ProductionHeader";
import { BlockersPanel } from "../../components/BlockersPanel";
import { QualityPanel } from "../../components/QualityPanel";
import { Card, CardHeader } from "../../components/ui/Card";
import { EmptyState, ErrorState, SkeletonRows } from "../../components/ui/States";
import { FilmIcon, GpuIcon } from "../../components/ui/icons";
import { isActive, PIPELINE_STAGES } from "../../types/pipeline";
import type { LatestRuns, PipelineRun } from "../../types/pipeline";
import { isGpuJobActive, isGpuJobWaiting } from "../../types/system";
import { deriveProgress, parseStep, STEP_SHAPE, type StepId } from "../../lib/projectPhase";
import { formatDateTime, formatRelative } from "../../lib/format";
import styles from "./WorkspacePage.module.css";

function anyStageActive(runs: LatestRuns | undefined): boolean {
  if (!runs) return false;
  return Object.values(runs).some(isActive);
}

// The run the creator most needs to see: whatever is in flight, else the
// most recently finished one. Purely a choice of which PipelineRun row to
// show - its status/message are the backend's words, not re-derived.
function focusRun(runs: LatestRuns | undefined): PipelineRun | null {
  if (!runs) return null;
  const all = Object.values(runs).filter((r): r is PipelineRun => r !== null);
  const active = all.find(isActive);
  if (active) return active;
  return all.sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0] ?? null;
}

const STAGE_LABEL = Object.fromEntries(PIPELINE_STAGES.map((s) => [s.stage, s.label])) as Record<string, string>;
STAGE_LABEL.produce = "Produce";
STAGE_LABEL.editable = "Editable project";

const BUSY_REASON = "Another operation is already in progress for this production.";

export function WorkspacePage() {
  const { videoId } = useParams<{ videoId: string }>();
  const queryClient = useQueryClient();
  const [search, setSearch] = useSearchParams();
  // null = automatic (scripts.project.produce_uses_scenes decides);
  // true/false = the creator's explicit override, sent as `scenes`.
  const [scenesOverride, setScenesOverride] = useState<boolean | null>(null);
  const [showLog, setShowLog] = useState(false);

  const projectQuery = useQuery({
    queryKey: ["project", videoId],
    queryFn: () => getProject(videoId!),
    enabled: !!videoId,
  });

  const statusQuery = useQuery({
    queryKey: ["project-status", videoId],
    queryFn: () => getProjectStatus(videoId!),
    enabled: !!videoId,
    refetchInterval: 10_000,
  });

  const runsQuery = useQuery({
    queryKey: ["pipeline-runs", videoId],
    queryFn: () => listRuns(videoId!),
    enabled: !!videoId,
    // Poll fast while something is in flight so the journey feels live;
    // fall back to a slow trickle otherwise (a CLI run on the same
    // project still needs to be reflected eventually).
    refetchInterval: (query) => (anyStageActive(query.state.data) ? 2_500 : 15_000),
  });

  const assetsQuery = useQuery({
    queryKey: ["project-assets", videoId],
    queryFn: () => getAssets(videoId!),
    enabled: !!videoId,
    refetchInterval: 15_000,
  });

  const findingsQuery = useQuery({
    queryKey: ["research-findings", videoId],
    queryFn: () => getResearchFindings(videoId!),
    enabled: !!videoId,
  });

  // The picture source is stored on the production (Assets step); Produce
  // reads it there rather than keeping a second copy in this page.
  const sourcingQuery = useQuery({
    queryKey: ["sourcing", videoId],
    queryFn: () => getSourcing(videoId!),
    enabled: !!videoId,
    refetchInterval: 30_000,
  });

  const gpuQuery = useQuery({
    queryKey: ["gpu-jobs", videoId],
    queryFn: () => listProjectGpuJobs(videoId!),
    enabled: !!videoId,
    refetchInterval: 6_000,
  });

  const busy = anyStageActive(runsQuery.data);
  const wasBusy = useRef(false);
  // When a run finishes, whatever it produced (render, assets, verdict,
  // title, research) is on disk now - refetch immediately rather than
  // waiting for each panel's own poll interval.
  useEffect(() => {
    if (wasBusy.current && !busy && videoId) {
      for (const key of ["project-assets", "project", "project-status", "gpu-jobs", "research-findings", "research-influence", "research-intelligence", "profile", "review-decisions", "sourcing", "owner-media"]) {
        queryClient.invalidateQueries({ queryKey: [key, videoId] });
      }
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    }
    wasBusy.current = busy;
  }, [busy, videoId, queryClient]);

  // The same for remote renders: the moment the GPU queue for this project
  // goes quiet, the images (and the resume-ability of Produce) are on disk.
  const gpuOpen = (gpuQuery.data ?? []).filter((j) => isGpuJobActive(j) || isGpuJobWaiting(j)).length;
  const hadGpuOpen = useRef(0);
  useEffect(() => {
    if (hadGpuOpen.current > 0 && gpuOpen === 0 && videoId) {
      queryClient.invalidateQueries({ queryKey: ["project-assets", videoId] });
      queryClient.invalidateQueries({ queryKey: ["project-status", videoId] });
    }
    hadGpuOpen.current = gpuOpen;
  }, [gpuOpen, videoId, queryClient]);

  if (!videoId) return <ErrorState title="No project specified" />;

  const focus = focusRun(runsQuery.data);
  const assets = assetsQuery.data;
  const status = statusQuery.data;
  const project = projectQuery.data;
  const progress = deriveProgress(project, assets, status, runsQuery.data, findingsQuery.data);
  // Open on the step the creator is in, unless they chose one.
  const step: StepId = parseStep(search.get("step")) ?? progress.current.id;
  const goTo = (next: StepId) => {
    setSearch({ step: next }, { replace: false });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const waitingForGpu = !!focus && focus.status === "NEEDS_ATTENTION" && !!focus.data?.waiting_for_gpu;
  const gpuLanded = waitingForGpu && gpuQuery.data !== undefined && gpuOpen === 0;
  const gpuFailed = (gpuQuery.data ?? []).filter((j) => j.state === "FAILED");
  const fullLengthSeconds = project?.experiment?.full_length_seconds ?? null;
  // An excerpt only while it is actually shorter than what it is meant to be:
  // once it has been produced at full length the flag on disk is stale, and
  // the length that exists is the one that matters.
  const isExcerpt =
    !!fullLengthSeconds &&
    (project?.duration_seconds ?? 0) > 0 &&
    (project?.duration_seconds ?? 0) < fullLengthSeconds - 1;
  const stepIndex = STEP_SHAPE.findIndex((s) => s.id === step);
  const prevStep = STEP_SHAPE[stepIndex - 1];
  const nextStep = STEP_SHAPE[stepIndex + 1];

  if (projectQuery.isError) {
    return (
      <ErrorState
        title="Couldn't open this production"
        where={`GET /api/v1/projects/${videoId}/`}
        description={(projectQuery.error as Error).message}
        hint="It may have been deleted, or the link is wrong. Productions live in the Studio."
        action={<Link to="/" className={styles.textLink}>Back to the Studio</Link>}
      />
    );
  }

  const pictures = sourcingQuery.data?.pictures;
  const produceControls = (
    <div className={styles.produceControls}>
      <div className={styles.field}>
        <span className={styles.fieldLabel}>Pictures</span>
        <button type="button" className={styles.sourceSummary} onClick={() => goTo("assets")} title="Change how pictures are sourced">
          {pictures ? pictures.reason : "Checking…"}
        </button>
      </div>
      <label className={styles.field}>
        <span className={styles.fieldLabel}>Shot planning</span>
        <select
          className={styles.select}
          value={scenesOverride === null ? "auto" : scenesOverride ? "scenes" : "plates"}
          onChange={(e) => setScenesOverride(e.target.value === "auto" ? null : e.target.value === "scenes")}
          disabled={busy}
          aria-label="Image mode"
        >
          <option value="auto">Automatic</option>
          <option value="scenes">One image per storyboard scene</option>
          <option value="plates">A single plate set</option>
        </select>
      </label>
      <StageActionButton
        videoId={videoId}
        stage="produce"
        label={waitingForGpu ? "Resume production" : "Produce"}
        params={scenesOverride === null ? {} : { scenes: scenesOverride }}
        disabled={busy || pictures?.source === "blocked"}
        disabledReason={pictures?.source === "blocked" ? pictures.reason : BUSY_REASON}
        size="md"
      />
    </div>
  );

  return (
    <div className={styles.page}>
      <ProductionHeader
        videoId={videoId}
        project={project}
        assets={assets}
        status={status}
        progress={progress}
        step={step}
        onStep={goTo}
      />

      {projectQuery.isLoading ? (
        <SkeletonRows count={5} />
      ) : (
        <div className={styles.workstation}>
          <div className={styles.canvasCol} key={step}>
            {step === "idea" && (
              <>
                <Section title="The idea" lede="What you asked for, and how the studio understood it.">
                  <dl className={styles.facts}>
                    <Fact label="In your words">{project?.experiment?.goal_text || <span className={styles.muted}>Started from the catalogue, not a sentence.</span>}</Fact>
                    <Fact label="Working title">{project?.selected_title || "—"}</Fact>
                    <Fact label="Length">
                      {fullLengthSeconds ? `${Math.round(fullLengthSeconds / 60)} minutes` : project?.duration_seconds ? `${Math.round(project.duration_seconds / 60)} minutes` : "—"}
                      {isExcerpt && <span className={styles.muted}> · an excerpt exists so far</span>}
                    </Fact>
                    <Fact label="Created">{formatDateTime((project as { created_utc?: string } | undefined)?.created_utc)}</Fact>
                  </dl>
                </Section>
                <Section
                  title="Niche, format & style"
                  lede="How the studio understood this production. Change anything here - research, the script, the imagery, the sound and the edit all follow it on the next Produce."
                >
                  <CreativeProfilePanel videoId={videoId} disabled={busy} />
                </Section>
                {isExcerpt && fullLengthSeconds && (
                  <Section title="This is an excerpt" lede={`What exists is ${Math.round(project?.duration_seconds ?? 0)}s of a production meant to run ${Math.round(fullLengthSeconds / 60)} minutes. Producing at full length re-plans the shots and reuses every image already made.`}>
                    <StageActionButton
                      videoId={videoId}
                      stage="produce"
                      label={`Produce at full length (${Math.round(fullLengthSeconds / 60)} min)`}
                      params={{ duration: fullLengthSeconds }}
                      disabled={busy}
                      disabledReason={BUSY_REASON}
                      size="md"
                    />
                  </Section>
                )}
              </>
            )}

            {step === "research" && (
              <>
                <Section
                  title="Research"
                  lede="What this film should feel like, who does it well, and what the evidence says. Findings set pacing, movement, dissolves and the sound layers - not just the words."
                >
                  <ResearchPanel videoId={videoId} disabled={busy} disabledReason={BUSY_REASON} />
                </Section>
                <Section
                  title="Competitor analysis"
                  lede="The YouTube videos this one will compete with: their reach, runtime, titles, thumbnails and what their viewers say. Paste any YouTube link into Ask research to study it too."
                >
                  <CompetitorIntelPanel
                    videoId={videoId}
                    state={project?.status?.youtube_intelligence ?? null}
                    error={project?.status?.youtube_intelligence_error ?? null}
                  />
                </Section>
              </>
            )}

            {step === "direction" && (
              <>
                <Section
                  title="Creative direction"
                  lede="Your brief and the sourced findings become a visual direction and a shot plan. Re-develop either at any time; later steps reuse what still fits."
                  actions={
                    <div className={styles.actionRow}>
                      <StageActionButton videoId={videoId} stage="creative" label="Develop direction" params={{ force: true }} disabled={busy} disabledReason={BUSY_REASON} variant="secondary" size="md" />
                      <StageActionButton videoId={videoId} stage="storyboard" label="Re-plan the shots" params={{ force: true }} disabled={busy} disabledReason={BUSY_REASON} variant="secondary" size="md" />
                    </div>
                  }
                >
                  <ResearchInfluencePanel videoId={videoId} />
                </Section>
              </>
            )}

            {step === "assets" && (
              <>
                <Section
                  title="Pictures & sound"
                  lede="Content Machine sources everything by default. Override it here: generate with ComfyUI, bring in licensed media, or choose from your own library."
                  actions={<Link to={`/media?project=${encodeURIComponent(videoId)}`} className={styles.textLink}>Open the library</Link>}
                >
                  <AssetSourcingPanel
                    videoId={videoId}
                    busy={busy}
                    busyReason={BUSY_REASON}
                    hasStoryboard={!!assets?.storyboard}
                    searchHint={project?.experiment?.goal_text || project?.selected_title || ""}
                  />
                </Section>
                <Section
                  title="Scene by scene"
                  lede="One ranked list per scene: your own library, licensed stock and a planned generation together, each with its reasoning and its licence. Searching reads and ranks only - it downloads, generates and spends nothing, and first use of external media is your explicit approval."
                >
                  <SceneSourcingPanel videoId={videoId} disabled={busy} />
                </Section>
                <Section title="In this production" lede="Every image with the scene and prompt it came from, the composed audio with each layer's licence, and the shot plan.">
                  <AssetsPanel videoId={videoId} />
                </Section>
              </>
            )}

            {step === "production" && (
              <>
                <Section
                  title={assets?.video ? "The cut" : "Production"}
                  lede={assets?.video ? `Rendered ${formatDateTime(assets.video.modified_utc)}.` : "Bring the direction, the pictures and the sound together into a film. Finished work is reused."}
                  bare
                >
                  {assetsQuery.isLoading && <SkeletonRows count={3} />}
                  {assets && (assets.video || assets.images.length > 0 ? (
                    <DeliverablePanel videoId={videoId} />
                  ) : (
                    <EmptyState
                      icon={<FilmIcon width={24} height={24} />}
                      title="Nothing rendered yet"
                      description="Produce to research, direct, gather assets and cut the film in one pass."
                    />
                  ))}
                </Section>
                <Section title="Produce" lede="Your library picks take priority. AI imagery waits for a capable creator computer; it is never silently replaced with abstract placeholders.">
                  {produceControls}
                </Section>
                <Section
                  title="Does it look and sound right for what it is?"
                  lede="Measured against this production's own intent - darkness, stillness and a steady bed are what a sleep video is for. Findings inform your review; only objective defects block it."
                  actions={
                    <StageActionButton
                      videoId={videoId}
                      stage="quality"
                      label="Re-assess"
                      disabled={busy || !assets?.video}
                      disabledReason={busy ? BUSY_REASON : "Render the film first."}
                      variant="secondary"
                      size="md"
                    />
                  }
                >
                  <QualityPanel videoId={videoId} assessedAt={status?.quality?.generated_utc ?? null} />
                </Section>
                <details className={styles.disclosure}>
                  <summary>Stage by stage</summary>
                  {runsQuery.isError && (
                    <ErrorState compact title="Couldn't load pipeline state" where={`GET /api/v1/projects/${videoId}/pipeline-runs/`} description={(runsQuery.error as Error).message} />
                  )}
                  {runsQuery.data && (
                    <PipelineStageGraph videoId={videoId} runs={runsQuery.data} projectBusy={busy} diskStatus={project?.status ?? undefined} />
                  )}
                </details>
              </>
            )}

            {step === "review" && <ReviewPanel videoId={videoId} />}

            {step === "publish" && (
              <>
                <Section title="Hand-off" lede="What leaves the studio: the film, its thumbnails and metadata package, and an editable Kdenlive project of this exact cut." bare>
                  {assets?.video ? <DeliverablePanel videoId={videoId} /> : (
                    <EmptyState compact icon={<FilmIcon width={22} height={22} />} title="Nothing to hand off yet" description="Produce and approve the film first." />
                  )}
                </Section>
                {assets?.video && (
                  <Section
                    title="Editable project"
                    lede="A Kdenlive project of this exact edit, with project-local media and a provenance manifest, as one downloadable archive. It does not re-render."
                    actions={
                      <StageActionButton
                        videoId={videoId}
                        stage="editable"
                        label={assets.editing?.archive ? "Rebuild editable project" : "Build editable project"}
                        disabled={busy}
                        disabledReason={BUSY_REASON}
                        size="md"
                      />
                    }
                  />
                )}
                <Section title="Publishing" lede="Uploading is not connected yet. When it is, an approved film is the only thing that can be published - approval stays your decision.">
                  {project?.publish?.approved_by_human ? (
                    <p className={styles.ok}>Approved - ready to publish by hand.</p>
                  ) : (
                    <p className={styles.muted}>Not approved yet. Review the film first.</p>
                  )}
                </Section>
              </>
            )}

            <div className={styles.stepNav}>
              {prevStep ? (
                <button type="button" className={styles.stepNavButton} onClick={() => goTo(prevStep.id)}>
                  <span className={styles.stepNavHint}>Previous</span>
                  {prevStep.label}
                </button>
              ) : <span />}
              {nextStep && (
                <button type="button" className={`${styles.stepNavButton} ${styles.stepNavNext}`} onClick={() => goTo(nextStep.id)}>
                  <span className={styles.stepNavHint}>Next</span>
                  {nextStep.label}
                </button>
              )}
            </div>
          </div>

          {/* ---- Inspector: what is happening, and what stands in the way ---- */}
          <aside className={styles.inspector}>
            {focus && (
              <Card className={`${styles.jobCard} ${isActive(focus) ? styles.jobCardLive : ""}`} data-testid="activity-card">
                <CardHeader
                  eyebrow={isActive(focus) ? "Working now" : "Last run"}
                  title={STAGE_LABEL[focus.stage] ?? focus.stage}
                  description={`started ${formatRelative(focus.started_at ?? focus.created_at)}${
                    focus.finished_at ? ` · finished ${formatRelative(focus.finished_at)}` : ""
                  }`}
                  actions={<StatusBadge status={focus.status} />}
                />
                {focus.message && (
                  <p className={focus.status === "FAILED" ? styles.jobError : waitingForGpu ? styles.jobWarning : styles.jobMessage}>
                    {focus.message}
                  </p>
                )}
                {isActive(focus) && (
                  <p className={styles.jobHint}>You can keep working; this page updates the moment it lands.</p>
                )}
                {focus.status === "FAILED" && (
                  <p className={styles.jobHint}>Everything finished so far is kept. Fix the cause, then run it again - completed work is reused.</p>
                )}
                {focus.log_tail && (
                  <div>
                    <button type="button" className={styles.logToggle} onClick={() => setShowLog((v) => !v)}>
                      {showLog ? "Hide log" : "Show log"}
                    </button>
                    {showLog && <pre className={styles.log}>{focus.log_tail}</pre>}
                  </div>
                )}
              </Card>
            )}

            <ResearchDock videoId={videoId} project={project} busy={busy} onOpen={() => goTo("research")} />

            {(gpuQuery.data ?? []).length > 0 && (
              <Card className={styles.gpuCard}>
                <CardHeader
                  eyebrow="Creator computer"
                  title={gpuOpen ? `${gpuOpen} image job${gpuOpen === 1 ? "" : "s"} queued` : gpuFailed.length ? "An image job failed" : "Images landed"}
                  actions={<span className={`${styles.gpuIcon} ${gpuOpen ? styles.gpuIconLive : ""}`}><GpuIcon /></span>}
                />
                {gpuLanded && (
                  <div className={styles.resume}>
                    <p className={styles.resumeText}>The images are here. Continue to pick them up - nothing is regenerated.</p>
                    <StageActionButton videoId={videoId} stage="produce" label="Continue production" disabled={busy} disabledReason={BUSY_REASON} />
                  </div>
                )}
                <details className={styles.disclosure}>
                  <summary>Job history</summary>
                  <GpuJobsPanel videoId={videoId} compact />
                </details>
              </Card>
            )}

            <Card id="blockers">
              <CardHeader
                eyebrow="Before approval"
                title={
                  status
                    ? status.verdict === "NOT_RENDERED"
                      ? "Not rendered yet"
                      : status.blocking.length > 0
                        ? `${status.blocking.length} thing${status.blocking.length === 1 ? "" : "s"} to settle`
                        : "Clear to review"
                    : "Checking…"
                }
              />
              {statusQuery.isError && (
                <ErrorState compact title="Couldn't load the review gate" description={(statusQuery.error as Error).message} />
              )}
              {status && <BlockersPanel videoId={videoId} blocking={status.blocking} />}
            </Card>

          </aside>
        </div>
      )}
    </div>
  );
}

function Section({ title, lede, actions, children, bare = false }: { title: string; lede?: string; actions?: ReactNode; children?: ReactNode; bare?: boolean }) {
  return (
    <section className={`${styles.section} ${bare ? styles.sectionBare : ""}`}>
      <header className={styles.sectionHead}>
        <div>
          <h2 className={styles.sectionTitle}>{title}</h2>
          {lede && <p className={styles.sectionLede}>{lede}</p>}
        </div>
        {actions && <div className={styles.sectionActions}>{actions}</div>}
      </header>
      {children}
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.fact}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
