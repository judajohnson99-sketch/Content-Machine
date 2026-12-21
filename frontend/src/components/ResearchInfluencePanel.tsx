import { useQuery } from "@tanstack/react-query";
import { getResearchInfluence } from "../api/research";
import { Badge } from "./ui/Badge";
import { EmptyState, SkeletonRows } from "./ui/States";
import { SearchIcon } from "./ui/icons";
import type { ResearchDecision, UnappliedDirective } from "../types/research";
import styles from "./ResearchInfluencePanel.module.css";

// What each directive is, in the operator's language rather than the
// parameter name the pipeline uses. A parameter with no entry here is still
// shown - the list is a courtesy, not a filter, so a new directive never
// goes invisible because this map was not updated.
const PARAMETER_LABEL: Record<string, string> = {
  seconds_per_scene: "How long each shot is held",
  transition_seconds: "How long each dissolve runs",
  motion_style: "How the camera moves",
  typical_duration_seconds: "How long videos in this niche run",
  audio_emphasis: "Which sound layers lead",
  scene_count: "How many shots this video is cut into",
};

function describeValue(parameter: string, value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value !== "number") return String(value);
  if (parameter === "typical_duration_seconds") {
    return value >= 3600
      ? `${(value / 3600).toFixed(1)} hours`
      : `${Math.round(value / 60)} minutes`;
  }
  if (parameter.endsWith("_seconds")) return `${value}s`;
  return String(value);
}

function hostname(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function Decision({
  decision,
  applied,
  reason,
}: {
  decision: ResearchDecision;
  applied: boolean;
  /** Why the build did not take it, when it did not. The server always
   *  supplies one; an older artefact written before reasons existed does
   *  not, and that absence is shown as such rather than invented here. */
  reason?: string;
}) {
  return (
    <li className={styles.decision}>
      <div className={styles.decisionHead}>
        <span className={styles.parameter}>
          {PARAMETER_LABEL[decision.parameter] ?? decision.parameter}
        </span>
        <span className={styles.value}>{describeValue(decision.parameter, decision.value)}</span>
        <Badge tone={applied ? "success" : "neutral"}>
          {applied ? "applied to this build" : "recorded, not applied"}
        </Badge>
      </div>
      <p className={styles.rationale}>{decision.rationale}</p>
      {!applied && reason && (
        <p className={styles.notAppliedReason}>
          <strong>Not applied:</strong> {reason}
        </p>
      )}
      <div className={styles.evidence}>
        {decision.origin === "style" ? (
          <Badge tone="accent">
            {decision.confidence === "OPERATOR" ? "your creative style" : "inferred style"}
          </Badge>
        ) : (
          <Badge tone={decision.confidence === "VERIFIED" ? "success" : "warning"}>
            {decision.confidence.toLowerCase()}
          </Badge>
        )}
        {decision.source_urls.slice(0, 4).map((url) => (
          <a key={url} href={url} target="_blank" rel="noreferrer" className={styles.source}>
            {hostname(url)}
          </a>
        ))}
        {decision.source_urls.length > 4 && (
          <span className={styles.more}>+{decision.source_urls.length - 4} more</span>
        )}
      </div>
    </li>
  );
}

// Shows what sourced research changed about this production, and - just as
// importantly - what it did not. "Research-driven" is a claim, and this is
// where a person checks it: every directive carries the sentences and URLs
// it came from, and whether the build actually used it.
export function ResearchInfluencePanel({ videoId }: { videoId: string }) {
  const query = useQuery({
    queryKey: ["research-influence", videoId],
    queryFn: () => getResearchInfluence(videoId),
    enabled: !!videoId,
  });

  if (query.isLoading) return <SkeletonRows count={2} />;

  const influence = query.data;
  if (!influence || influence.researched === false) {
    return (
      <EmptyState
        icon={<SearchIcon width={22} height={22} />}
        title="Research has not run yet"
        description="Run research to find out how this niche is actually made, and to let those findings set pacing, movement, dissolves and the sound layers."
      />
    );
  }

  if (influence.decisions.length === 0) {
    return (
      <p className={styles.nothing}>
        Research ran, and nothing it found changes a production parameter. The
        stage defaults stand - which is the honest outcome, not a failure.
      </p>
    );
  }

  // Research and the creative style can both propose a value for the same
  // parameter; only the one whose value the build used counts as applied.
  const isApplied = (decision: ResearchDecision) => {
    if (!(decision.parameter in influence.applied)) return false;
    const used = influence.applied[decision.parameter];
    const rivals = influence.decisions.filter((d) => d.parameter === decision.parameter);
    if (rivals.length < 2) return true;
    return typeof used === "number" && typeof decision.value === "number"
      ? Math.abs(used - decision.value) < 0.01
      : used === decision.value;
  };
  // The reason the build gives for not taking a directive, by parameter.
  const reasonFor = (parameter: string): string | undefined =>
    influence.suggested_not_applied.find(
      (entry: UnappliedDirective) => entry.parameter === parameter)?.reason
    ?? (influence.applied[parameter] === undefined
      ? "this artefact was written before reasons were recorded; re-run the storyboard to get one"
      : undefined);

  return (
    <div>
      <ul className={styles.list}>
        {influence.decisions.map((decision) => (
          <Decision
            key={`${decision.parameter}-${decision.origin ?? "research"}-${String(decision.value)}`}
            decision={decision}
            applied={isApplied(decision)}
            reason={reasonFor(decision.parameter)}
          />
        ))}
      </ul>
      {influence.scene_count != null && (
        <p className={styles.outcome}>
          This plan is {influence.scene_count} shot{influence.scene_count === 1 ? "" : "s"}
          {influence.timeline_seconds != null &&
            ` across ${Math.round(influence.timeline_seconds / 60)} minutes`}
          .
        </p>
      )}
      {influence.suggested_not_applied.length > 0 && (
        <div className={styles.notApplied}>
          <p className={styles.notAppliedHead}>
            Recorded but not applied by the current build - each with the reason:
          </p>
          <ul className={styles.notAppliedList}>
            {influence.suggested_not_applied.map((entry: UnappliedDirective) => (
              <li key={entry.parameter}>
                <span className={styles.parameter}>
                  {PARAMETER_LABEL[entry.parameter] ?? entry.parameter}
                </span>
                <span className={styles.value}>
                  {describeValue(entry.parameter, entry.value)}
                </span>
                <span className={styles.reason}>{entry.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
