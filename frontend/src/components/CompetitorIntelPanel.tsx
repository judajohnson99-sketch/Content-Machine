import { useQuery } from "@tanstack/react-query";
import { getCompetitorIntel } from "../api/research";
import { formatRelative } from "../lib/format";
import type { EvidenceBasis, IntelPattern, IntelReference, IntelVideo } from "../types/research";
import type { Tone } from "../lib/statusTokens";
import { Badge } from "./ui/Badge";
import { EmptyState, SkeletonRows } from "./ui/States";
import { SearchIcon } from "./ui/icons";
import styles from "./CompetitorIntelPanel.module.css";

interface Props {
  videoId: string;
  /** status.youtube_intelligence / _error from the production, when it did not run. */
  state?: string | null;
  error?: string | null;
}

const BASIS: Record<EvidenceBasis, { tone: Tone; label: string; explain: string }> = {
  measured: { tone: "success", label: "measured", explain: "Counted from YouTube's own numbers or thumbnail pixels" },
  metadata: { tone: "neutral", label: "creator metadata", explain: "What uploaders wrote: titles and tags" },
  inferred: { tone: "warning", label: "inferred", explain: "This studio's reading of the measured patterns" },
};

const TOPIC: Record<string, string> = {
  duration: "Runtime", business: "Reach & engagement", concept: "Competition",
  audience: "Audience", titles: "Titles", thumbnails: "Thumbnails",
};

function count(n: number | null | undefined): string {
  if (n == null) return "—";
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(Math.round(n));
}

function runtime(seconds: number): string {
  if (seconds >= 5400) return `${(seconds / 3600).toFixed(1)} h`;
  if (seconds >= 120) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds)} s`;
}

// What the videos this one competes with measurably do - and what the
// studio reads into it. Every line says which of the three it is, so a
// creator can tell a count from a guess at a glance. Opportunities lead
// because they are what the creative brief is asked to act on.
export function CompetitorIntelPanel({ videoId, state, error }: Props) {
  const query = useQuery({
    queryKey: ["research-intelligence", videoId],
    queryFn: () => getCompetitorIntel(videoId),
    refetchInterval: 20_000,
  });

  if (query.isLoading) return <SkeletonRows count={3} />;
  const intel = query.data;
  if (!intel || !intel.videos.length) {
    return (
      <div className={styles.panel}>
        {state && state !== "OK" && error && (
          <p className={state === "FAILED" ? styles.failure : styles.notice} role="note">
            {state === "FAILED" ? "Competitor analysis failed: " : "Competitor analysis did not run: "}
            {error}
          </p>
        )}
        <EmptyState
          compact
          icon={<SearchIcon width={22} height={22} />}
          title="No competitor analysis yet"
          description="Research studies the YouTube videos this production will compete with - their reach, runtime, titles, thumbnails and what their viewers ask for."
        />
        {intel?.references?.length ? <References refs={intel.references} /> : null}
      </div>
    );
  }

  const byTopic = new Map<string, IntelPattern[]>();
  for (const p of intel.patterns) {
    byTopic.set(p.topic, [...(byTopic.get(p.topic) ?? []), p]);
  }

  return (
    <div className={styles.panel} data-testid="competitor-intel">
      <div className={styles.summary}>
        <Stat value={String(intel.videos.length)} label={`${intel.compared === "long-form" ? "long-form " : ""}videos compared`} />
        <Stat value={String(intel.thumbnails_measured ?? 0)} label="thumbnails measured" />
        <Stat value={String(intel.audience?.comments_read ?? 0)} label="viewer comments read" />
        {intel.analyzed_utc && <span className={styles.when}>analysed {formatRelative(intel.analyzed_utc)}</span>}
      </div>

      <div className={styles.legend}>
        {(Object.keys(BASIS) as EvidenceBasis[]).map((b) => (
          <span key={b} className={styles.legendItem}>
            <Badge tone={BASIS[b].tone}>{BASIS[b].label}</Badge>
            <span>{BASIS[b].explain}</span>
          </span>
        ))}
      </div>

      {intel.opportunities.length > 0 && (
        <section className={styles.block}>
          <h3 className={styles.heading}>Opportunities</h3>
          <p className={styles.sub}>Handed to the creative brief, which writes the title, description and image direction from them.</p>
          <ul className={styles.list}>
            {intel.opportunities.map((p) => <Pattern key={p.statement} pattern={p} />)}
          </ul>
        </section>
      )}

      <section className={styles.block}>
        <h3 className={styles.heading}>What the evidence shows</h3>
        {[...byTopic.entries()].map(([topic, items]) => (
          <div key={topic} className={styles.topic}>
            <span className={styles.topicLabel}>{TOPIC[topic] ?? topic}</span>
            <ul className={styles.list}>
              {items.map((p) => <Pattern key={p.statement} pattern={p} />)}
            </ul>
          </div>
        ))}
      </section>

      <section className={styles.block}>
        <h3 className={styles.heading}>Fastest-growing competitors</h3>
        <p className={styles.sub}>Ranked by views per day since upload. Thumbnails are shown from YouTube; only their pixels' averages are kept.</p>
        <div className={styles.videos}>
          {intel.videos.slice(0, 8).map((v) => <VideoRow key={v.video_id} video={v} />)}
        </div>
      </section>

      {intel.references?.length ? <References refs={intel.references} /> : null}
    </div>
  );
}

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <span className={styles.stat}>
      <span className={styles.statValue}>{value}</span>
      <span className={styles.statLabel}>{label}</span>
    </span>
  );
}

function Pattern({ pattern }: { pattern: IntelPattern }) {
  const basis = BASIS[pattern.basis];
  return (
    <li className={styles.pattern}>
      <Badge tone={basis.tone} title={basis.explain}>{basis.label}</Badge>
      <span className={styles.statement}>{pattern.statement}</span>
      {pattern.evidence_urls.length > 0 && (
        <a className={styles.evidence} href={pattern.evidence_urls[0]} target="_blank" rel="noreferrer"
           title={pattern.evidence_urls.join("\n")}>
          {pattern.evidence_urls.length === 1 ? "1 video" : `${pattern.evidence_urls.length} videos`}
        </a>
      )}
    </li>
  );
}

function VideoRow({ video }: { video: IntelVideo }) {
  return (
    <a className={styles.video} href={video.url} target="_blank" rel="noreferrer">
      <span className={styles.thumbWrap}>
        {video.thumbnail_url ? (
          <img className={styles.thumb} src={video.thumbnail_url} alt="" loading="lazy" referrerPolicy="no-referrer" />
        ) : <span className={styles.thumb} />}
        {video.thumbnail && (
          <span className={styles.swatch} style={{ background: video.thumbnail.average_colour }}
                title={`brightness ${video.thumbnail.brightness}, saturation ${video.thumbnail.saturation}, ${video.thumbnail.temperature}`} />
        )}
      </span>
      <span className={styles.videoText}>
        <span className={styles.videoTitle}>{video.title}</span>
        <span className={styles.videoMeta}>
          {video.channel_title} · {runtime(video.duration_seconds)} · {count(video.views)} views
        </span>
      </span>
      <span className={styles.videoNumbers}>
        <span><strong>{count(video.views_per_day)}</strong>/day</span>
        {video.outlier_ratio != null && <span><strong>{video.outlier_ratio >= 10 ? Math.round(video.outlier_ratio) : video.outlier_ratio.toFixed(1)}×</strong> subs</span>}
        {video.engagement_rate != null && <span><strong>{(video.engagement_rate * 100).toFixed(1)}%</strong> engaged</span>}
      </span>
    </a>
  );
}

function References({ refs }: { refs: IntelReference[] }) {
  return (
    <section className={styles.block}>
      <h3 className={styles.heading}>Links you asked about</h3>
      {refs.map((ref) => (
        <div key={ref.url} className={styles.topic}>
          <a className={styles.refLink} href={ref.url} target="_blank" rel="noreferrer">{ref.url}</a>
          <ul className={styles.list}>
            {ref.patterns.map((p) => <Pattern key={p.statement} pattern={p} />)}
          </ul>
        </div>
      ))}
    </section>
  );
}
