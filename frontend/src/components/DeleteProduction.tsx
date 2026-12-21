import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { deleteProject, getDeletionPlan } from "../api/projects";
import { Button } from "./ui/Button";
import { InlineSpinner } from "./ui/States";
import { TrashIcon } from "./ui/icons";
import styles from "./DeleteProduction.module.css";

const CONFIRM_WORD = "delete";

// What each removed path is, in the creator's words. The raw path stays
// beside it: this is the one place where being exact matters more than
// being friendly.
function describePath(path: string, videoId: string): string {
  if (path === `projects/${videoId}`) return "The production: renders, images, audio, revisions and logs";
  if (path.startsWith("research/briefs/")) return "Its research brief";
  if (path.startsWith("research/findings/")) return "Its research findings";
  if (path.startsWith("research/directives/")) return "What research changed about the build";
  if (path.startsWith("research/subjects/")) return "Its subject research";
  if (path.startsWith("experiments/derived/")) return "The concept derived for it";
  return path;
}

interface DialogProps {
  videoId: string;
  title?: string | null;
  onClose: () => void;
  /** Called after the server confirms deletion. */
  onDeleted?: () => void;
}

// Deleting is the one irreversible thing the dashboard can do, so the
// dialog shows the server's own plan first - what goes, what is protected
// because something else shares it, which queued image jobs are cancelled -
// and only then asks for the confirming word. The server refuses a
// published or running production regardless; this is the second lock on
// that door, not the only one.
export function DeleteProductionDialog({ videoId, title, onClose, onDeleted }: DialogProps) {
  const queryClient = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");

  useEffect(() => {
    if (typeof dialog.current?.showModal === "function") dialog.current.showModal();
    else dialog.current?.setAttribute("open", "");
  }, []);

  const plan = useQuery({
    queryKey: ["deletion-plan", videoId],
    queryFn: () => getDeletionPlan(videoId),
    staleTime: 0,
  });

  const mutation = useMutation({
    mutationFn: () => deleteProject(videoId, reason.trim()),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["recent-runs"] });
      queryClient.removeQueries({ queryKey: ["project", videoId] });
      onDeleted?.();
      onClose();
    },
  });

  const name = title || plan.data?.title || videoId;
  const refused = (plan.data?.refusals.length ?? 0) > 0;
  const ready = !!plan.data && !refused && typed.trim().toLowerCase() === CONFIRM_WORD && !mutation.isPending;

  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-label={`Delete ${name}`}
      onCancel={(e) => {
        e.preventDefault();
        if (!mutation.isPending) onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && !mutation.isPending) onClose();
      }}
    >
      <form
        className={styles.body}
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) mutation.mutate();
        }}
      >
        <header className={styles.head}>
          <span className={styles.headIcon} aria-hidden="true"><TrashIcon width={18} height={18} /></span>
          <div>
            <h2 className={styles.title}>Delete “{name}”?</h2>
            <p className={styles.lede}>This cannot be undone.</p>
          </div>
        </header>

        {plan.isLoading && <InlineSpinner label="Checking what this would remove…" />}
        {plan.isError && (
          <p role="alert" className={styles.error}>
            Couldn't check what deleting would remove: {(plan.error as Error).message}
          </p>
        )}

        {plan.data && (
          <>
            {refused && (
              <div className={styles.refusal} role="alert">
                <strong>It can't be deleted right now</strong>
                <ul>{plan.data.refusals.map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            )}

            <section className={styles.group} aria-label="Removed">
              <h3 className={styles.groupTitle}>Removed</h3>
              <ul className={styles.list}>
                {plan.data.remove.map((path) => (
                  <li key={path}>
                    <span>{describePath(path, videoId)}</span>
                    <code className={styles.path}>{path}</code>
                  </li>
                ))}
                {plan.data.cancel_jobs.length > 0 && (
                  <li>
                    <span>
                      {plan.data.cancel_jobs.length} image job{plan.data.cancel_jobs.length === 1 ? "" : "s"} still
                      queued for it on the creator computer (cancelled)
                    </span>
                  </li>
                )}
              </ul>
            </section>

            {plan.data.keep.length > 0 && (
              <section className={styles.group} aria-label="Kept">
                <h3 className={`${styles.groupTitle} ${styles.keepTitle}`}>Kept, because it is shared</h3>
                <ul className={styles.list}>
                  {plan.data.keep.map((k) => <li key={`${k.path}-${k.why}`}><span>{k.why}</span></li>)}
                </ul>
              </section>
            )}

            {!refused && (
              <>
                <label className={styles.field}>
                  <span className={styles.fieldLabel}>
                    Type <strong>{CONFIRM_WORD}</strong> to confirm
                  </span>
                  <input
                    className={styles.input}
                    value={typed}
                    onChange={(e) => setTyped(e.target.value)}
                    aria-label={`Type ${CONFIRM_WORD} to confirm`}
                    autoComplete="off"
                    spellCheck={false}
                    autoFocus
                  />
                </label>
                <label className={styles.field}>
                  <span className={styles.fieldLabel}>Why (optional, kept in the deletion record)</span>
                  <input
                    className={styles.input}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="e.g. test run, wrong idea"
                    aria-label="Reason for deletion"
                  />
                </label>
              </>
            )}
          </>
        )}

        {mutation.isError && (
          <p role="alert" className={styles.error}>
            {mutation.error instanceof Error ? mutation.error.message : "Deletion failed."}
          </p>
        )}

        <div className={styles.actions}>
          <Button type="button" variant="ghost" onClick={onClose} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" variant="danger" disabled={!ready}>
            {mutation.isPending ? "Deleting…" : "Delete permanently"}
          </Button>
        </div>
      </form>
    </dialog>
  );
}

interface ButtonProps {
  videoId: string;
  title?: string | null;
  disabled?: boolean;
  disabledReason?: string;
  /** Where to go once it is gone; defaults to the Studio. */
  redirectTo?: string | null;
  variant?: "danger" | "ghost";
  size?: "sm" | "md";
  label?: string;
}

// The visible way in: a labelled button that opens the dialog.
export function DeleteProduction({
  videoId, title, disabled, disabledReason, redirectTo = "/", variant = "ghost", size = "sm", label = "Delete",
}: ButtonProps) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant={variant}
        size={size}
        className={variant === "ghost" ? styles.trigger : undefined}
        onClick={() => setOpen(true)}
        disabled={disabled}
        title={disabled ? disabledReason : "Delete this production permanently"}
      >
        <TrashIcon width={15} height={15} /> {label}
      </Button>
      {open && (
        <DeleteProductionDialog
          videoId={videoId}
          title={title}
          onClose={() => setOpen(false)}
          onDeleted={() => {
            if (redirectTo) navigate(redirectTo);
          }}
        />
      )}
    </>
  );
}
