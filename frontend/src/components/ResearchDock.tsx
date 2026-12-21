import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getResearchFindings } from "../api/research";
import { triggerStage } from "../api/pipeline";
import { ApiError } from "../api/client";
import { newClientRequestId } from "../lib/clientRequestId";
import { formatRelative } from "../lib/format";
import type { ProjectDetail } from "../types/project";
import { Card, CardHeader } from "./ui/Card";
import { Button } from "./ui/Button";
import { BookIcon } from "./ui/icons";
import styles from "./ResearchDock.module.css";

interface Props {
  videoId: string;
  project: ProjectDetail | undefined;
  /** Something is running for this production; asking now would be refused. */
  busy: boolean;
  onOpen: () => void;
}

// Research, available from every step. Shows what the studio knows and
// where it came from, says plainly when research failed and why, and takes
// a question at any point - the answer is searched, sourced and added to
// the findings, and what research changes about the build is re-derived.
export function ResearchDock({ videoId, project, busy, onOpen }: Props) {
  const queryClient = useQueryClient();
  const [question, setQuestion] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const findingsQuery = useQuery({
    queryKey: ["research-findings", videoId],
    queryFn: () => getResearchFindings(videoId),
  });

  const ask = useMutation({
    mutationFn: (params: Record<string, unknown>) => triggerStage(videoId, "research", newClientRequestId(), params),
    onSuccess: () => {
      setNotice(null);
      setQuestion("");
      queryClient.invalidateQueries({ queryKey: ["pipeline-runs", videoId] });
    },
    onError: (e: unknown) =>
      setNotice(e instanceof ApiError && e.status === 409
        ? "Something else is running for this production - ask again when it finishes."
        : e instanceof Error ? e.message : "Could not start research."),
  });

  const findings = findingsQuery.data;
  const status = project?.status ?? {};
  const failed = status.competitor_research === "FAILED" || status.subject_research === "FAILED" || status.research_question === "FAILED";
  const error = status.research_error;
  const observations = findings?.findings.filter((f) => f.kind === "observation").length ?? 0;
  const questions = findings?.questions ?? [];

  return (
    <Card className={styles.card} data-testid="research-dock">
      <CardHeader
        eyebrow="Research"
        title={findings ? `${observations} sourced finding${observations === 1 ? "" : "s"}` : failed ? "Research failed" : "Not researched yet"}
        description={findings ? `via ${findings.provider} · ${formatRelative(findings.researched_utc)}` : undefined}
        actions={<span className={styles.icon}><BookIcon width={16} height={16} /></span>}
      />
      {failed && error && (
        <p className={styles.error} role="alert">{error}</p>
      )}
      {!findings && !failed && (
        <p className={styles.muted}>Every production is researched before it is built. Produce starts with it, or run it now.</p>
      )}
      {status.youtube_intelligence && status.youtube_intelligence !== "OK" && status.youtube_intelligence_error && (
        <p className={styles.warning}>Competitor analysis {status.youtube_intelligence === "FAILED" ? "failed" : "did not run"}: {status.youtube_intelligence_error}</p>
      )}
      {findings?.reference_only && (
        <p className={styles.warning}>Background reference only - no web or YouTube source answered, so nothing here says what competing videos do.</p>
      )}

      {findings && (
        <form
          className={styles.ask}
          onSubmit={(e) => {
            e.preventDefault();
            if (question.trim().length >= 4) ask.mutate({ question: question.trim() });
          }}
        >
          <input
            className={styles.input}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask a question, or paste a YouTube link to study"
            aria-label="Ask a research question or paste a YouTube link"
            maxLength={300}
            disabled={busy}
          />
          <Button type="submit" size="sm" variant="secondary" disabled={busy || ask.isPending || question.trim().length < 4}>
            {ask.isPending ? "Asking…" : "Ask"}
          </Button>
        </form>
      )}

      {questions.length > 0 && (
        <ul className={styles.questions}>
          {questions.slice(-3).reverse().map((q) => (
            <li key={`${q.question}-${q.asked_utc}`}>
              <span className={styles.question}>“{q.question}”</span>
              <span className={styles.meta}>
                {q.findings} {q.provider === "youtube-intelligence" ? "measured finding" : "sourced answer"}{q.findings === 1 ? "" : "s"} · {formatRelative(q.asked_utc)}
              </span>
            </li>
          ))}
        </ul>
      )}

      <div className={styles.actions}>
        <Button
          size="sm"
          variant={findings ? "ghost" : "primary"}
          onClick={() => ask.mutate({ force: !!findings || failed })}
          disabled={busy || ask.isPending}
          title={busy ? "Wait for the current run to finish." : undefined}
        >
          {findings ? "Research again" : failed ? "Retry research" : "Run research"}
        </Button>
        <button type="button" className={styles.link} onClick={onOpen}>Open findings</button>
      </div>
      {notice && <p className={styles.error} role="alert">{notice}</p>}
    </Card>
  );
}
