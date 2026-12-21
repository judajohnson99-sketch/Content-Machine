import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { deleteProject, listAllProjects, setArchived } from "../../api/projects";
import { DeleteProductionDialog } from "../../components/DeleteProduction";
import { getReadiness, listRecentRuns } from "../../api/system";
import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorState } from "../../components/ui/States";
import { Button } from "../../components/ui/Button";
import { ArchiveIcon, ArrowRightIcon, CheckIcon, FilmIcon, FolderIcon, MoreIcon, SearchIcon, SparkIcon, TrashIcon } from "../../components/ui/icons";
import { isReviewable } from "../../lib/projectStatus";
import { formatRelative } from "../../lib/format";
import { fileUrl } from "../../api/assets";
import { gpuStateLabel, statusTone } from "../../lib/statusTokens";
import type { ProjectSummary } from "../../types/project";
import type { PipelineRun } from "../../types/pipeline";
import styles from "./DashboardPage.module.css";

const STAGE_LABEL: Record<string, string> = {
  research: "Researching", creative: "Writing the direction", storyboard: "Storyboarding",
  scenes: "Creating scene images", audio: "Composing the sound", visuals: "Creating visuals",
  run: "Assembling & rendering", produce: "Producing", editable: "Packaging the edit",
};

type Filter = "all" | "progress" | "review" | "approved" | "archived";

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "progress", label: "In progress" },
  { id: "review", label: "Awaiting review" },
  { id: "approved", label: "Approved" },
  { id: "archived", label: "Archived" },
];

const PROMPTS = [
  "A 2-hour rain-on-glass sleep film with slow violet light",
  "30 minutes of a warm study room at dusk, no narration",
  "One hour of a winter forest at night, wind and distant owls",
];

function newestFirst(a: ProjectSummary, b: ProjectSummary) {
  return (a.created_utc ?? "") < (b.created_utc ?? "") ? 1 : -1;
}

function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return "Working late.";
  if (h < 12) return "Good morning.";
  if (h < 18) return "Good afternoon.";
  return "Good evening.";
}

function matches(p: ProjectSummary, filter: Filter): boolean {
  switch (filter) {
    case "all": return !p.archived;
    case "archived": return !!p.archived;
    case "review": return !p.archived && !p.approved && isReviewable(p.overall_status);
    case "approved": return !p.archived && !!p.approved;
    case "progress": return !p.archived && !p.approved && !isReviewable(p.overall_status);
  }
}

// The studio's front room. It answers, in order: what do you want to make
// next, what were you in the middle of, what is waiting on your eyes, and -
// only then - everything else you have made.
export function DashboardPage() {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [goal, setGoal] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  // Archived ones too: the "Archived" view is where they are restored or
  // cleared out for good.
  const projects = useQuery({
    queryKey: ["projects", "all"],
    queryFn: listAllProjects,
    refetchInterval: 20_000, // live-computed on the server, no cache (plan §9)
  });
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const toggleSelected = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const stopSelecting = () => {
    setSelecting(false);
    setSelected(new Set());
  };
  const activity = useQuery({ queryKey: ["recent-runs"], queryFn: listRecentRuns, refetchInterval: 8_000 });
  const readiness = useQuery({ queryKey: ["readiness"], queryFn: getReadiness, refetchInterval: 30_000 });

  const data = projects.data;
  const active = useMemo(() => activity.data?.active ?? [], [activity.data]);
  const runningFor = useMemo(() => new Map(active.map((r) => [r.video_id, r])), [active]);
  const titleOf = useMemo(() => new Map((data ?? []).map((p) => [p.video_id, p.selected_title || p.video_id])), [data]);

  const live = (data ?? []).filter((p) => !p.archived);
  const reviewQueue = useMemo(() => live.filter((p) => !p.approved && isReviewable(p.overall_status)).sort(newestFirst), [live]);

  // The one production to put in front of you: whatever is running, else
  // the newest you haven't finished.
  const featured = useMemo(() => {
    const sorted = [...live].sort(newestFirst);
    return sorted.find((p) => runningFor.has(p.video_id)) ?? sorted.find((p) => !p.approved) ?? null;
  }, [live, runningFor]);

  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: 0, progress: 0, review: 0, approved: 0, archived: 0 };
    for (const p of data ?? []) for (const f of FILTERS) if (matches(p, f.id)) c[f.id] += 1;
    return c;
  }, [data]);

  const filtered = useMemo(() => {
    const rows = (data ?? []).filter((p) => matches(p, filter)).sort(newestFirst);
    if (!query.trim()) return rows;
    const q = query.trim().toLowerCase();
    return rows.filter(
      (p) =>
        p.video_id.toLowerCase().includes(q) ||
        (p.selected_title ?? "").toLowerCase().includes(q) ||
        (p.niche ?? "").toLowerCase().includes(q),
    );
  }, [data, query, filter]);

  const failures = useMemo(
    () => {
      // One line per production: four identical failures of the same run
      // are one problem, not four.
      const seen = new Set<string>();
      return (activity.data?.recent ?? [])
        .filter((r) => r.status === "FAILED" && !seen.has(r.video_id) && !!seen.add(r.video_id))
        .slice(0, 3);
    },
    [activity.data],
  );

  const gpu = readiness.data?.depicted_imagery;

  const startFromGoal = (text: string) => {
    const g = text.trim();
    navigate(g ? `/projects/new?goal=${encodeURIComponent(g)}` : "/projects/new");
  };

  return (
    <div className={styles.page}>
      <section className={styles.hero} aria-label="Start something">
        <p className={styles.greeting}>{greeting()}</p>
        <h1 className={styles.heroTitle}>
          What are we making <em>tonight?</em>
        </h1>
        <form
          className={styles.composer}
          onSubmit={(e) => {
            e.preventDefault();
            startFromGoal(goal);
          }}
        >
          <SparkIcon className={styles.composerIcon} width={18} height={18} />
          <input
            className={styles.composerInput}
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="Describe a film - its length, mood, imagery and sound…"
            aria-label="Describe a new production"
          />
          <Button type="submit" variant="primary">
            Start <ArrowRightIcon width={16} height={16} />
          </Button>
        </form>
        <div className={styles.prompts}>
          {PROMPTS.map((p) => (
            <button key={p} type="button" className={styles.prompt} onClick={() => startFromGoal(p)}>
              {p}
            </button>
          ))}
        </div>
      </section>

      {projects.isLoading && <div className={styles.skeletonFeature} aria-hidden="true" />}

      {projects.isError && (
        <ErrorState
          title="Couldn't load your productions"
          where="GET /api/v1/projects/"
          description={(projects.error as Error).message}
          hint="The studio server did not answer. If it is down, start it and retry; if your session expired, reload to sign in again."
          action={<Button size="sm" onClick={() => projects.refetch()}>Retry</Button>}
        />
      )}

      {data && data.length === 0 && (
        <EmptyState
          icon={<FolderIcon width={26} height={26} />}
          title="Your first film starts with a sentence"
          description="Describe it above. The studio researches it, plans the look and sound, and builds it - stopping for your review before anything is published."
        />
      )}

      {data && data.length > 0 && (
        <>
          <div className={styles.now}>
            {featured && (
              <FeaturedProduction project={featured} run={runningFor.get(featured.video_id)} />
            )}

            <aside className={styles.side}>
              <section className={styles.panel} aria-label="Awaiting your review">
                <header className={styles.panelHead}>
                  <h2 className={styles.panelTitle}>Awaiting your eyes</h2>
                  <Link to="/review" className={styles.panelLink}>
                    Review <ArrowRightIcon width={14} height={14} />
                  </Link>
                </header>
                {reviewQueue.length === 0 ? (
                  <p className={styles.muted}>Nothing is waiting on a decision.</p>
                ) : (
                  <ul className={styles.miniList}>
                    {reviewQueue.slice(0, 4).map((p) => (
                      <li key={p.video_id}>
                        <Link to={`/review?project=${p.video_id}`} className={styles.miniRow}>
                          <Thumb project={p} className={styles.miniThumb} />
                          <span className={styles.miniMain}>
                            <span className={styles.miniTitle}>{p.selected_title || p.video_id}</span>
                            <StatusBadge status={p.overall_status} />
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
                {reviewQueue.length > 4 && <p className={styles.muted}>and {reviewQueue.length - 4} more</p>}
              </section>

              <section className={styles.panel} aria-label="Studio activity">
                <header className={styles.panelHead}>
                  <h2 className={styles.panelTitle}>In the studio</h2>
                  {gpu && (
                    <span className={`${styles.gpuChip} ${styles[`tone_${statusTone(gpu.state)}`]}`} title={gpu.detail}>
                      {gpuStateLabel(gpu.state)}
                    </span>
                  )}
                </header>
                {active.length === 0 && failures.length === 0 && (
                  <p className={styles.muted}>Quiet. Nothing is running right now.</p>
                )}
                <ul className={styles.activity}>
                  {active.map((run) => (
                    <ActivityRow key={run.id} run={run} title={titleOf.get(run.video_id) ?? run.video_id} />
                  ))}
                  {failures.map((run) => (
                    <ActivityRow key={run.id} run={run} title={titleOf.get(run.video_id) ?? run.video_id} />
                  ))}
                </ul>
              </section>
            </aside>
          </div>

          <section className={styles.library} aria-label="Your productions">
            <header className={styles.libraryHead}>
              <h2 className={styles.sectionTitle}>Productions</h2>
              <div className={styles.filters} role="tablist" aria-label="Filter productions">
                {FILTERS.map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    role="tab"
                    aria-selected={filter === f.id}
                    className={`${styles.filter} ${filter === f.id ? styles.filterActive : ""}`}
                    onClick={() => setFilter(f.id)}
                  >
                    {f.label}
                    <span className={styles.filterCount}>{counts[f.id]}</span>
                  </button>
                ))}
              </div>
              <label className={styles.search}>
                <SearchIcon width={15} height={15} />
                <input
                  type="search"
                  placeholder="Find a production"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  aria-label="Search productions"
                />
              </label>
              <Button size="sm" variant={selecting ? "secondary" : "ghost"} onClick={() => (selecting ? stopSelecting() : setSelecting(true))}>
                {selecting ? "Done" : "Select"}
              </Button>
            </header>

            {selecting && (
              <SelectionBar
                selected={filtered.filter((p) => selected.has(p.video_id))}
                allVisible={filtered}
                onSelectAll={() => setSelected(new Set(filtered.map((p) => p.video_id)))}
                onClear={() => setSelected(new Set())}
                onDelete={() => setBulkDeleting(true)}
                onDone={stopSelecting}
                busyIds={runningFor}
              />
            )}

            {filtered.length === 0 ? (
              <EmptyState compact title="Nothing here" description={query ? "No production matches that search." : "No productions in this view yet."} />
            ) : (
              <div className={styles.grid}>
                {filtered.map((p, i) => (
                  <ProjectTile
                    key={p.video_id}
                    project={p}
                    run={runningFor.get(p.video_id)}
                    index={i}
                    selecting={selecting}
                    selected={selected.has(p.video_id)}
                    onToggle={() => toggleSelected(p.video_id)}
                    onDelete={() => setDeleting(p)}
                  />
                ))}
              </div>
            )}
          </section>
          {deleting && (
            <DeleteProductionDialog
              videoId={deleting.video_id}
              title={deleting.selected_title}
              onClose={() => setDeleting(null)}
            />
          )}
          {bulkDeleting && (
            <BulkDeleteDialog
              projects={(data ?? []).filter((p) => selected.has(p.video_id))}
              onClose={() => setBulkDeleting(false)}
              onFinished={stopSelecting}
            />
          )}
        </>
      )}
    </div>
  );
}

function Thumb({ project, className }: { project: ProjectSummary; className: string }) {
  return (
    <span className={className}>
      {project.preview_image ? (
        <img src={fileUrl(project.video_id, project.preview_image)} alt="" loading="lazy" />
      ) : (
        <FilmIcon width={18} height={18} />
      )}
    </span>
  );
}

function FeaturedProduction({ project, run }: { project: ProjectSummary; run?: PipelineRun }) {
  const reviewable = isReviewable(project.overall_status);
  return (
    <Link to={`/projects/${project.video_id}`} className={styles.feature} aria-label={`Continue ${project.selected_title || project.video_id}`}>
      <span className={styles.featureStill}>
        {project.preview_image ? (
          <img src={fileUrl(project.video_id, project.preview_image)} alt="" />
        ) : (
          <span className={styles.featureEmpty}><FilmIcon width={28} height={28} /></span>
        )}
      </span>
      <span className={styles.featureScrim} aria-hidden="true" />
      <span className={styles.featureBody}>
        <span className={styles.featureEyebrow}>
          {run ? <><span className={styles.liveDot} aria-hidden="true" /> {STAGE_LABEL[run.stage] ?? run.stage}</> : "Continue where you left off"}
        </span>
        <span className={styles.featureTitle}>{project.selected_title || project.video_id}</span>
        <span className={styles.featureMeta}>
          <StatusBadge status={run ? run.status : project.overall_status} />
          <span>{project.niche ? project.niche.replace(/_/g, " ") : "production"}</span>
          <span>·</span>
          <span>started {formatRelative(project.created_utc)}</span>
        </span>
        <span className={styles.featureCta}>
          {reviewable ? "Open and review" : "Open production"} <ArrowRightIcon width={16} height={16} />
        </span>
      </span>
    </Link>
  );
}

function ActivityRow({ run, title }: { run: PipelineRun; title: string }) {
  const at = run.finished_at ?? run.started_at ?? run.created_at;
  const failed = run.status === "FAILED";
  return (
    <li>
      <Link to={`/projects/${run.video_id}`} className={styles.activityRow}>
        <span className={`${styles.activityDot} ${failed ? styles.activityDotFailed : styles.activityDotLive}`} aria-hidden="true" />
        <span className={styles.activityMain}>
          <span className={styles.activityTitle}>{title}</span>
          <span className={styles.activityMeta}>
            {failed ? "Stopped" : STAGE_LABEL[run.stage] ?? run.stage} · {formatRelative(at)}
          </span>
          {failed && run.message && <span className={styles.activityMessage}>{run.message}</span>}
        </span>
      </Link>
    </li>
  );
}

function ProjectTile({
  project, run, index, selecting, selected, onToggle, onDelete,
}: {
  project: ProjectSummary;
  run?: PipelineRun;
  index: number;
  selecting: boolean;
  selected: boolean;
  onToggle: () => void;
  onDelete: () => void;
}) {
  const body = (
    <>
      <span className={styles.tileStill}>
        {project.preview_image ? (
          <img src={fileUrl(project.video_id, project.preview_image)} alt="" loading="lazy" />
        ) : (
          <span className={styles.tileEmpty}><FilmIcon width={20} height={20} /></span>
        )}
        <span className={styles.tileStatus}>
          <StatusBadge status={run ? run.status : project.overall_status} />
        </span>
        {selecting && (
          <span className={`${styles.tileCheck} ${selected ? styles.tileCheckOn : ""}`} aria-hidden="true">
            {selected && <CheckIcon width={13} height={13} />}
          </span>
        )}
      </span>
      <span className={styles.tileBody}>
        <span className={styles.tileTitle}>{project.selected_title || project.video_id}</span>
        <span className={styles.tileMeta}>
          {project.niche ? project.niche.replace(/_/g, " ") : "production"} · {formatRelative(project.created_utc)}
          {project.archived && " · archived"}
        </span>
      </span>
    </>
  );
  const style = { animationDelay: `${Math.min(index, 12) * 30}ms` };
  if (selecting) {
    return (
      <button
        type="button"
        className={`${styles.tile} ${styles.tileSelectable} ${selected ? styles.tileSelected : ""}`}
        style={style}
        onClick={onToggle}
        aria-pressed={selected}
        aria-label={`Select ${project.selected_title || project.video_id}`}
      >
        {body}
      </button>
    );
  }
  return (
    <div className={styles.tileWrap} style={style}>
      <Link to={`/projects/${project.video_id}`} className={styles.tile}>
        {body}
      </Link>
      <TileMenu project={project} busy={!!run} onDelete={onDelete} />
    </div>
  );
}

// Per-production actions, on the tile itself: archiving is the reversible
// way to tidy up, deleting the permanent one (behind its own confirmation).
function TileMenu({ project, busy, onDelete }: { project: ProjectSummary; busy: boolean; onDelete: () => void }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  const archive = useMutation({
    mutationFn: () => setArchived(project.video_id, !project.archived),
    onSuccess: () => {
      setOpen(false);
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
  const name = project.selected_title || project.video_id;
  return (
    <div className={styles.tileMenu} ref={ref}>
      <button
        type="button"
        className={styles.tileMenuButton}
        aria-label={`Actions for ${name}`}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <MoreIcon width={16} height={16} />
      </button>
      {open && (
        <div className={styles.menu} role="menu">
          <Link role="menuitem" className={styles.menuItem} to={`/projects/${project.video_id}`}>
            <ArrowRightIcon width={14} height={14} /> Open
          </Link>
          <button role="menuitem" type="button" className={styles.menuItem} onClick={() => archive.mutate()} disabled={archive.isPending}>
            <ArchiveIcon width={14} height={14} /> {project.archived ? "Restore" : "Archive"}
          </button>
          <button
            role="menuitem"
            type="button"
            className={`${styles.menuItem} ${styles.menuDanger}`}
            onClick={() => {
              setOpen(false);
              onDelete();
            }}
            disabled={busy}
            title={busy ? "Wait for the current run to finish" : undefined}
          >
            <TrashIcon width={14} height={14} /> Delete…
          </button>
          {archive.isError && <p className={styles.menuError}>{(archive.error as Error).message}</p>}
        </div>
      )}
    </div>
  );
}

function SelectionBar({
  selected, allVisible, onSelectAll, onClear, onDelete, onDone, busyIds,
}: {
  selected: ProjectSummary[];
  allVisible: ProjectSummary[];
  onSelectAll: () => void;
  onClear: () => void;
  onDelete: () => void;
  onDone: () => void;
  busyIds: Map<string, PipelineRun>;
}) {
  const queryClient = useQueryClient();
  const allArchived = selected.length > 0 && selected.every((p) => p.archived);
  const archive = useMutation({
    mutationFn: async () => {
      for (const p of selected) await setArchived(p.video_id, !allArchived);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
    onSuccess: onDone,
  });
  const running = selected.filter((p) => busyIds.has(p.video_id)).length;
  return (
    <div className={styles.selectionBar} role="toolbar" aria-label="Selected productions">
      <span className={styles.selectionCount}>
        {selected.length === 0 ? "Choose productions" : `${selected.length} selected`}
      </span>
      <button type="button" className={styles.selectionLink} onClick={selected.length === allVisible.length ? onClear : onSelectAll}>
        {selected.length === allVisible.length && allVisible.length > 0 ? "Clear" : `Select all ${allVisible.length}`}
      </button>
      <span className={styles.selectionSpacer} />
      <Button size="sm" variant="secondary" disabled={selected.length === 0 || archive.isPending} onClick={() => archive.mutate()}>
        <ArchiveIcon width={14} height={14} /> {allArchived ? "Restore" : "Archive"}
      </Button>
      <Button
        size="sm"
        variant="danger"
        disabled={selected.length === 0 || running > 0}
        title={running > 0 ? "Some selected productions are running; wait for them to finish" : undefined}
        onClick={onDelete}
      >
        <TrashIcon width={14} height={14} /> Delete…
      </Button>
      {archive.isError && <span className={styles.menuError}>{(archive.error as Error).message}</span>}
    </div>
  );
}

// Deleting several at once: the same server plan and refusals as one at a
// time, applied production by production so a refused one (published, or
// running) is reported and the rest still go.
function BulkDeleteDialog({ projects, onClose, onFinished }: { projects: ProjectSummary[]; onClose: () => void; onFinished: () => void }) {
  const queryClient = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState("");
  const [results, setResults] = useState<Record<string, string>>({});
  useEffect(() => {
    if (typeof dialog.current?.showModal === "function") dialog.current.showModal();
    else dialog.current?.setAttribute("open", "");
  }, []);
  const run = useMutation({
    mutationFn: async () => {
      for (const p of projects) {
        try {
          await deleteProject(p.video_id, "bulk delete from the Studio");
          setResults((r) => ({ ...r, [p.video_id]: "deleted" }));
        } catch (e) {
          setResults((r) => ({ ...r, [p.video_id]: e instanceof Error ? e.message : "refused" }));
        }
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
  const done = run.isSuccess;
  const failed = Object.entries(results).filter(([, v]) => v !== "deleted");
  return (
    <dialog ref={dialog} className={styles.bulkDialog} aria-label={`Delete ${projects.length} productions`}
      onCancel={(e) => { e.preventDefault(); if (!run.isPending) { if (done) onFinished(); onClose(); } }}>
      <form className={styles.bulkBody} onSubmit={(e) => { e.preventDefault(); if (typed.trim().toLowerCase() === "delete") run.mutate(); }}>
        <h2 className={styles.bulkTitle}>Delete {projects.length} production{projects.length === 1 ? "" : "s"}?</h2>
        <p className={styles.muted}>
          Each one's renders, images, audio, revisions and research are removed for good. Anything shared - your
          library media, a concept another production uses - is kept. Published or running productions are refused.
        </p>
        <ul className={styles.bulkList}>
          {projects.map((p) => (
            <li key={p.video_id}>
              <span>{p.selected_title || p.video_id}</span>
              {results[p.video_id] && (
                <span className={results[p.video_id] === "deleted" ? styles.bulkOk : styles.bulkError}>
                  {results[p.video_id] === "deleted" ? "deleted" : results[p.video_id]}
                </span>
              )}
            </li>
          ))}
        </ul>
        {!done && (
          <label className={styles.bulkField}>
            <span className={styles.muted}>Type <strong>delete</strong> to confirm</span>
            <input className={styles.bulkInput} value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Type delete to confirm" autoComplete="off" autoFocus />
          </label>
        )}
        {done && failed.length > 0 && <p className={styles.bulkError}>{failed.length} could not be deleted; the reasons are listed above.</p>}
        <div className={styles.bulkActions}>
          {done ? (
            <Button variant="primary" onClick={() => { onFinished(); onClose(); }}>Done</Button>
          ) : (
            <>
              <Button variant="ghost" onClick={onClose} disabled={run.isPending}>Cancel</Button>
              <Button type="submit" variant="danger" disabled={typed.trim().toLowerCase() !== "delete" || run.isPending}>
                {run.isPending ? "Deleting…" : `Delete ${projects.length} permanently`}
              </Button>
            </>
          )}
        </div>
      </form>
    </dialog>
  );
}
