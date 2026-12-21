import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSourcing, setPictureSource } from "../api/projects";
import type { AssetSourcing, PictureSource, PictureSourceMode } from "../types/project";
import { OwnMediaPanel } from "./OwnMediaPanel";
import { LicensedMediaPicker } from "./LicensedMediaPicker";
import { StageActionButton } from "./StageActionButton";
import { Badge } from "./ui/Badge";
import { ErrorState, InlineSpinner } from "./ui/States";
import { CpuIcon, FolderIcon, ImageIcon, SparkIcon } from "./ui/icons";
import type { Tone } from "../lib/statusTokens";
import styles from "./AssetSourcingPanel.module.css";

interface Props {
  videoId: string;
  busy: boolean;
  busyReason: string;
  hasStoryboard: boolean;
  searchHint: string;
}

const MODES: { id: PictureSourceMode; label: string; hint: string; icon: typeof SparkIcon }[] = [
  { id: "automatic", label: "Let Content Machine decide", hint: "Your picks first, then ComfyUI; abstract plates only where they suit the film.", icon: SparkIcon },
  { id: "generated", label: "Generate with ComfyUI", hint: "One image per scene on your creator computer. Waits for it when it is off.", icon: CpuIcon },
  { id: "library", label: "Only media I choose", hint: "Your library or licensed media - nothing is generated.", icon: FolderIcon },
  { id: "procedural", label: "Abstract test plates", hint: "Fast placeholders. Never production-grade.", icon: ImageIcon },
];

const SOURCE_LABEL: Record<PictureSource, string> = {
  library: "Your chosen media",
  comfyui: "ComfyUI, starting now",
  comfyui_queued: "ComfyUI, queued for the creator computer",
  abstract: "Abstract plates",
  blocked: "Can't source pictures yet",
};

const SOURCE_TONE: Record<PictureSource, Tone> = {
  library: "success", comfyui: "success", comfyui_queued: "warning", abstract: "neutral", blocked: "danger",
};

type Tab = "generate" | "licensed" | "library";

// The Assets step's one control surface: how pictures are sourced (with
// Automatic the default), what the next Produce will actually do and why,
// and the three ways to supply them - generate with ComfyUI, licensed media,
// or your own library - each saying whether it is available right now.
export function AssetSourcingPanel({ videoId, busy, busyReason, hasStoryboard, searchHint }: Props) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["sourcing", videoId],
    queryFn: () => getSourcing(videoId),
    refetchInterval: 20_000,
  });
  const [tab, setTab] = useState<Tab | null>(null);
  const choose = useMutation({
    mutationFn: (mode: PictureSourceMode) => setPictureSource(videoId, mode),
    onSuccess: (data) => {
      queryClient.setQueryData(["sourcing", videoId], data);
      queryClient.invalidateQueries({ queryKey: ["project", videoId] });
    },
  });

  if (query.isLoading) return <InlineSpinner label="Checking where pictures can come from…" />;
  if (query.isError) {
    return <ErrorState compact title="Couldn't check the picture sources" where={`GET /api/v1/projects/${videoId}/sourcing/`} description={(query.error as Error).message} />;
  }
  const sourcing = query.data!;
  const comfy = sourcing.providers.comfyui;
  const active: Tab = tab ?? (sourcing.mode === "library" ? "library"
    : sourcing.mode === "generated" || comfy.available ? "generate" : "library");

  return (
    <div className={styles.panel}>
      <div className={styles.modes} role="radiogroup" aria-label="How pictures are sourced">
        {MODES.map((m) => {
          const Icon = m.icon;
          const selected = sourcing.mode === m.id;
          return (
            <button
              key={m.id}
              type="button"
              role="radio"
              aria-checked={selected}
              className={`${styles.mode} ${selected ? styles.modeOn : ""}`}
              onClick={() => !selected && choose.mutate(m.id)}
              disabled={choose.isPending || busy}
              title={busy ? busyReason : undefined}
            >
              <span className={styles.modeHead}>
                <Icon width={16} height={16} />
                <span className={styles.modeLabel}>{m.label}</span>
                {m.id === "automatic" && <span className={styles.recommended}>default</span>}
              </span>
              <span className={styles.modeHint}>{m.hint}</span>
              {m.id === "generated" && <Availability ok={comfy.available} warn={comfy.enrolled} text={comfy.available ? "ready" : comfy.enrolled ? "offline - will wait" : "not set up"} />}
            </button>
          );
        })}
      </div>
      {choose.isError && <p role="alert" className={styles.error}>{(choose.error as Error).message}</p>}

      <Decision sourcing={sourcing} />

      <div className={styles.tabs} role="tablist" aria-label="Ways to supply media">
        <TabButton id="generate" active={active} onSelect={setTab} label="Generate" badge={<Availability ok={comfy.available} warn={comfy.enrolled} text={comfy.available ? "ComfyUI ready" : comfy.enrolled ? "PC offline" : "not set up"} />} />
        <TabButton id="licensed" active={active} onSelect={setTab} label="Licensed media" badge={<Availability ok text="Openverse" />} />
        <TabButton id="library" active={active} onSelect={setTab} label="My library" badge={<Availability ok={sourcing.providers.library.available} text={`${sourcing.providers.library.images} pictures · ${sourcing.providers.library.audio} sounds`} />} />
      </div>

      <div className={styles.tabBody} role="tabpanel">
        {active === "generate" && (
          <div className={styles.generate}>
            <p className={styles.detail}>{comfy.detail}</p>
            {hasStoryboard ? (
              <div className={styles.row}>
                <StageActionButton
                  videoId={videoId}
                  stage="scenes"
                  label="Generate scene images now"
                  params={{ depicted: true }}
                  disabled={busy || !comfy.enrolled}
                  disabledReason={busy ? busyReason : "Enroll the creator computer or set COMFYUI_URL first."}
                  size="md"
                />
                <StageActionButton
                  videoId={videoId}
                  stage="scenes"
                  label="Regenerate all"
                  params={{ depicted: true, force: true }}
                  disabled={busy || !comfy.enrolled}
                  disabledReason={busy ? busyReason : "Enroll the creator computer or set COMFYUI_URL first."}
                  variant="ghost"
                  size="md"
                />
              </div>
            ) : (
              <div className={styles.row}>
                <StageActionButton videoId={videoId} stage="storyboard" label="Plan the shots first" disabled={busy} disabledReason={busyReason} size="md" variant="secondary" />
                <span className={styles.detail}>Scene images are made from the shot plan.</span>
              </div>
            )}
            <p className={styles.detail}>
              Images appear below as they land. For one-off prompts and model choice, use the{" "}
              <Link to={`/system/image-lab?project=${encodeURIComponent(videoId)}`} className={styles.link}>Image Lab</Link>.
            </p>
          </div>
        )}
        {active === "licensed" && <LicensedMediaPicker videoId={videoId} initialQuery={searchHint} disabled={busy} />}
        {active === "library" && <OwnMediaPanel videoId={videoId} disabled={busy} disabledReason={busyReason} />}
      </div>
    </div>
  );
}

function Decision({ sourcing }: { sourcing: AssetSourcing }) {
  const p = sourcing.pictures;
  const sound = Object.entries(sourcing.sound).filter(([, v]) => v === "library").map(([k]) => k);
  return (
    <div className={`${styles.decision} ${p.source === "blocked" ? styles.decisionBlocked : ""}`} aria-live="polite">
      <span className={styles.decisionLabel}>Next Produce</span>
      <div className={styles.decisionMain}>
        <Badge tone={SOURCE_TONE[p.source]}>{SOURCE_LABEL[p.source]}</Badge>
        <span className={styles.decisionReason}>{p.reason}</span>
      </div>
      <span className={styles.decisionSound}>
        Sound: {sound.length ? `your ${sound.join(", ")}; the rest composed for this film` : "composed for this film (choose your own or licensed sound below)"}.
      </span>
    </div>
  );
}

function TabButton({ id, active, onSelect, label, badge }: { id: Tab; active: Tab; onSelect: (t: Tab) => void; label: string; badge: ReactNode }) {
  return (
    <button type="button" role="tab" aria-selected={active === id} className={`${styles.tab} ${active === id ? styles.tabOn : ""}`} onClick={() => onSelect(id)}>
      <span>{label}</span>
      {badge}
    </button>
  );
}

function Availability({ ok, warn, text }: { ok?: boolean; warn?: boolean; text: string }) {
  return <span className={`${styles.avail} ${ok ? styles.availOk : warn ? styles.availWarn : styles.availOff}`}>{text}</span>;
}
