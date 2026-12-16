import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getAssets } from "../api/assets";
import { editStoryboard, type StoryboardEdit } from "../api/editor";
import { Button } from "./ui/Button";
import { Badge } from "./ui/Badge";
import { InlineSpinner } from "./ui/States";
import { StageActionButton } from "./StageActionButton";
import type { SceneSummary, SceneText } from "../types/assets";
import styles from "./SceneEditorPanel.module.css";

interface Props {
  videoId: string;
  disabled?: boolean;
}

// A touch editor for the film's plan: reorder shots, change how long each
// one holds, start footage later, and put words on a shot. It only sends
// edits; the server decides what is allowed and what is now out of date.
export function SceneEditorPanel({ videoId, disabled }: Props) {
  const queryClient = useQueryClient();
  const [stale, setStale] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const assets = useQuery({ queryKey: ["project-assets", videoId], queryFn: () => getAssets(videoId) });
  const scenes = assets.data?.storyboard?.scenes ?? [];

  const edit = useMutation({
    mutationFn: (change: StoryboardEdit) => editStoryboard(videoId, change),
    onSuccess: (result) => {
      setError(null);
      setStale(result.stale_stages.length > 0);
      void queryClient.invalidateQueries({ queryKey: ["project-assets", videoId] });
      void queryClient.invalidateQueries({ queryKey: ["project", videoId] });
    },
    onError: (e: unknown) => setError(e instanceof Error ? e.message : "That edit was refused."),
  });

  const move = (index: number, by: number) => {
    const ids = scenes.map((s) => s.scene_id);
    const target = index + by;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    edit.mutate({ operation: "reorder", scene_ids: ids });
  };

  if (assets.isLoading) return <InlineSpinner label="Loading the edit…" />;
  if (scenes.length === 0) {
    return <p className={styles.notice}>Build the storyboard first, then you can edit its shots here.</p>;
  }
  const busy = edit.isPending || !!disabled;

  return (
    <section className={styles.panel} aria-label="Edit the film">
      {stale && (
        <div className={styles.stale} role="status" aria-label="Render out of date">
          <span>Your edits are saved. The video has not been re-rendered yet.</span>
          <StageActionButton videoId={videoId} stage="produce" label="Render the edited film"
                             disabled={disabled} disabledReason="Another operation is already in progress." />
        </div>
      )}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      <ol className={styles.list}>
        {scenes.map((scene, index) => (
          <SceneRow key={scene.scene_id} scene={scene} index={index} last={scenes.length - 1}
                    busy={busy} onMove={move} onEdit={(change) => edit.mutate(change)} />
        ))}
      </ol>
    </section>
  );
}

function SceneRow({ scene, index, last, busy, onMove, onEdit }: {
  scene: SceneSummary; index: number; last: number; busy: boolean;
  onMove: (index: number, by: number) => void; onEdit: (change: StoryboardEdit) => void;
}) {
  const [duration, setDuration] = useState(String(scene.duration_seconds ?? ""));
  const [trim, setTrim] = useState(String(scene.trim_start_seconds ?? 0));
  const [content, setContent] = useState(scene.text?.content ?? "");
  const [position, setPosition] = useState<SceneText["position"]>(scene.text?.position ?? "bottom");
  const isVideo = scene.media_kind === "video";

  const saveText = () => {
    const words = content.trim();
    if (!words) {
      onEdit({ operation: "set_text", scene_id: scene.scene_id, text: null });
      return;
    }
    const length = scene.duration_seconds ?? 0;
    onEdit({
      operation: "set_text", scene_id: scene.scene_id,
      text: { content: words, position, start_seconds: scene.text?.start_seconds ?? 0,
              end_seconds: Math.min(scene.text?.end_seconds ?? length, length) || length },
    });
  };

  return (
    <li className={styles.scene}>
      <div className={styles.row}>
        <h4 className={styles.title}>
          {index + 1}. {scene.scene_id}{scene.section ? ` · ${scene.section}` : ""}
          {isVideo && <> <Badge tone="neutral">footage</Badge></>}
        </h4>
        <Button size="sm" variant="ghost" disabled={busy || index === 0}
                aria-label={`Move ${scene.scene_id} earlier`} onClick={() => onMove(index, -1)}>↑</Button>
        <Button size="sm" variant="ghost" disabled={busy || index === last}
                aria-label={`Move ${scene.scene_id} later`} onClick={() => onMove(index, 1)}>↓</Button>
      </div>
      <div className={styles.row}>
        <label className={styles.field}>
          Seconds on screen
          <input type="number" inputMode="decimal" min={0.5} step={0.5} value={duration}
                 aria-label={`Seconds for ${scene.scene_id}`} onChange={(e) => setDuration(e.target.value)} />
        </label>
        <Button size="sm" variant="primary" disabled={busy || !duration.trim()}
                onClick={() => onEdit({ operation: "set_duration", scene_id: scene.scene_id,
                                        duration_seconds: Number(duration) })}>
          Set length
        </Button>
        {isVideo && (
          <>
            <label className={styles.field}>
              Start the clip at (seconds)
              <input type="number" inputMode="decimal" min={0} step={0.5} value={trim}
                     aria-label={`Clip start for ${scene.scene_id}`} onChange={(e) => setTrim(e.target.value)} />
            </label>
            <Button size="sm" variant="primary" disabled={busy || !trim.trim()}
                    onClick={() => onEdit({ operation: "set_trim", scene_id: scene.scene_id,
                                            trim_start_seconds: Number(trim) })}>
              Set start
            </Button>
          </>
        )}
      </div>
      <div className={styles.row}>
        <label className={`${styles.field} ${styles.wide}`}>
          Words on this shot
          <textarea value={content} maxLength={200} placeholder="Leave empty for no text"
                    aria-label={`Text for ${scene.scene_id}`} onChange={(e) => setContent(e.target.value)} />
        </label>
        <label className={styles.field}>
          Where
          <select value={position} aria-label={`Text position for ${scene.scene_id}`}
                  onChange={(e) => setPosition(e.target.value as SceneText["position"])}>
            <option value="top">Top</option>
            <option value="center">Middle</option>
            <option value="bottom">Bottom</option>
          </select>
        </label>
        <Button size="sm" variant="primary" disabled={busy} onClick={saveText}>
          {content.trim() ? "Save text" : "Remove text"}
        </Button>
      </div>
    </li>
  );
}
