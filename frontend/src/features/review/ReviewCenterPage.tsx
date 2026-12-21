import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { listProjects } from "../../api/projects";
import { StatusBadge } from "../../components/StatusBadge";
import { ReviewPanel } from "../../components/ReviewPanel";
import { PageHeader } from "../../components/ui/PageHeader";
import { fileUrl } from "../../api/assets";
import { EmptyState, ErrorState, SkeletonRows } from "../../components/ui/States";
import { CheckCircleIcon, FilmIcon } from "../../components/ui/icons";
import { isReviewable } from "../../lib/projectStatus";
import styles from "./ReviewCenterPage.module.css";

export function ReviewCenterPage() {
  const [searchParams] = useSearchParams();
  // Deep-linked from the Dashboard's attention queue (?project=<id>) - a
  // pure client-side convenience, nothing the backend knows about.
  const [expanded, setExpanded] = useState<string | null>(searchParams.get("project"));

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["projects"],
    queryFn: listProjects,
    refetchInterval: 20_000, // live-computed on the server, no cache (plan §9)
  });

  const queue = (data ?? []).filter((p) => !p.archived && !p.approved && isReviewable(p.overall_status));
  const ready = queue.filter((p) => p.overall_status === "READY_FOR_REVIEW").length;
  const current = queue.find((p) => p.video_id === expanded) ?? null;

  return (
    <div className={styles.page}>
      <PageHeader
        eyebrow="Review"
        title="Your eyes, your call"
        description={
          data
            ? `${queue.length} film${queue.length === 1 ? "" : "s"} waiting · ${ready} clear to approve, ${queue.length - ready} with something to settle. Watch first, then decide - or send it back with notes.`
            : "Films waiting for your decision."
        }
      />

      {isLoading && <SkeletonRows count={4} />}
      {isError && (
        <ErrorState
          title="Couldn't load the review queue"
          description={(error as Error).message}
        />
      )}

      {data && queue.length === 0 && (
        <EmptyState
          icon={<CheckCircleIcon width={26} height={26} />}
          title="Nothing awaiting review."
          description="Every film is either still being made or already has your decision."
        />
      )}

      {data && queue.length > 0 && (
        <div className={styles.layout}>
          <ul className={styles.list} aria-label="Review queue">
            {queue.map((p) => {
              const open = expanded === p.video_id;
              return (
                <li key={p.video_id}>
                  <button
                    type="button"
                    className={`${styles.row} ${open ? styles.rowOpen : ""}`}
                    onClick={() => setExpanded(open ? null : p.video_id)}
                    aria-expanded={open}
                  >
                    <span className={styles.thumb}>
                      {p.preview_image ? <img src={fileUrl(p.video_id, p.preview_image)} alt="" loading="lazy" /> : <FilmIcon width={16} height={16} />}
                    </span>
                    <span className={styles.rowMain}>
                      <span className={styles.rowTitle}>{p.selected_title || p.video_id}</span>
                      <span className={styles.rowMeta}>
                        {p.video_id}
                        {p.niche ? ` · ${p.niche.replace(/_/g, " ")}` : ""}
                      </span>
                      <StatusBadge status={p.overall_status} />
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>

          <div className={styles.detail}>
            {current ? (
              <div className={styles.panelWrap} key={current.video_id}>
                <header className={styles.detailHead}>
                  <h2 className={styles.detailTitle}>{current.selected_title || current.video_id}</h2>
                  <Link to={`/projects/${current.video_id}`} className={styles.rowLink}>Open the production →</Link>
                </header>
                <ReviewPanel videoId={current.video_id} />
              </div>
            ) : (
              <EmptyState compact title="Choose a film" description="Pick one from the queue to watch it and decide." />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
