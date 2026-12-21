import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getProfile, saveProfile } from "../api/research";
import { ApiError } from "../api/client";
import { formatRelative } from "../lib/format";
import type { CreativeProfile, Editing, Pacing, ProfileChanges } from "../types/research";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { ErrorState, InlineSpinner } from "./ui/States";
import styles from "./CreativeProfilePanel.module.css";

interface Props {
  videoId: string;
  disabled?: boolean;
}

interface Draft {
  niche: string;
  format: string;
  audience: string;
  search: string;
  subject: string;
  visual: string;
  audio: string;
  tone: string;
  pacing: Pacing;
  editing: Editing;
}

const PACING: { value: Pacing; label: string; hint: string }[] = [
  { value: "slow", label: "Slow", hint: "Long holds - the picture settles" },
  { value: "moderate", label: "Moderate", hint: "Shot length follows the runtime" },
  { value: "brisk", label: "Brisk", hint: "Short shots - an explainer's cadence" },
];

const EDITING: { value: Editing; label: string; hint: string }[] = [
  { value: "dissolves", label: "Dissolves", hint: "Slow cross-fades between shots" },
  { value: "cuts", label: "Cuts", hint: "Near-instant changes" },
  { value: "mixed", label: "Mixed", hint: "Research and runtime decide" },
];

const ORIGIN: Record<CreativeProfile["origin"], string> = {
  goal: "Inferred from your goal",
  catalogue: "From a catalogue concept",
  project: "Read from this production's own details",
  none: "Not set yet",
};

const FIELD_LABEL: Record<string, string> = {
  niche: "niche", format: "format", audience: "audience", search: "competitor search", subject: "subject", visual: "look",
  audio: "sound", tone: "tone", pacing: "pacing", editing: "editing",
};

function toDraft(p: CreativeProfile): Draft {
  return {
    niche: p.niche.replace(/_/g, " "), format: p.format, audience: p.audience,
    search: (p.search ?? []).join(", "), subject: p.subject ?? "",
    visual: p.style.visual, audio: p.style.audio, tone: p.style.tone,
    pacing: p.style.pacing, editing: p.style.editing,
  };
}

// Only what the creator actually changed is sent, so an untouched field is
// never "edited" and never invalidates work that still fits.
function changesFrom(saved: Draft, draft: Draft): ProfileChanges {
  const out: ProfileChanges = {};
  const style: ProfileChanges["style"] = {};
  if (draft.niche.trim() !== saved.niche.trim()) out.niche = draft.niche.trim();
  if (draft.format.trim() !== saved.format.trim()) out.format = draft.format.trim();
  if (draft.audience.trim() !== saved.audience.trim()) out.audience = draft.audience.trim();
  if (draft.subject.trim() !== saved.subject.trim()) out.subject = draft.subject.trim();
  if (draft.search.trim() !== saved.search.trim()) {
    out.search = draft.search.split(",").map((q) => q.trim()).filter(Boolean).slice(0, 3);
  }
  for (const key of ["visual", "audio", "tone"] as const) {
    if (draft[key].trim() !== saved[key].trim()) style[key] = draft[key].trim();
  }
  if (draft.pacing !== saved.pacing) style.pacing = draft.pacing;
  if (draft.editing !== saved.editing) style.editing = draft.editing;
  if (Object.keys(style).length) out.style = style;
  return out;
}

// Niche, format and creative style: what the studio understood this
// production to be, in words a creator can change. Every field feeds the
// pipeline - niche and format steer research and competitor analysis, look
// and sound steer the image and sound direction, tone steers the script, and
// pacing and editing set shot and dissolve lengths. Saving never regenerates
// anything by itself: the next Produce redoes exactly what the edit touched.
export function CreativeProfilePanel({ videoId, disabled }: Props) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["profile", videoId],
    queryFn: () => getProfile(videoId),
    retry: false,
  });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (!dirty && query.data) setDraft(toDraft(query.data));
  }, [query.data, dirty]);

  const save = useMutation({
    mutationFn: (changes: ProfileChanges) => saveProfile(videoId, changes),
    onSuccess: (profile) => {
      queryClient.setQueryData(["profile", videoId], profile);
      setDirty(false);
      for (const key of ["project", "research-brief"]) {
        queryClient.invalidateQueries({ queryKey: [key, videoId] });
      }
    },
  });

  if (query.isLoading) return <InlineSpinner label="Reading the creative profile…" />;
  if (query.isError) {
    return (
      <ErrorState
        compact
        title="Couldn't read the creative profile"
        description={(query.error as Error).message}
      />
    );
  }
  const profile = query.data;
  if (!profile || !draft) return null;

  const saved = toDraft(profile);
  const changes = changesFrom(saved, draft);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setDraft((d) => (d ? { ...d, [key]: value } : d));
    setDirty(true);
  };
  const pending = profile.pending;

  return (
    <div className={styles.panel} data-testid="creative-profile">
      <div className={styles.meta}>
        <Badge tone={profile.origin === "none" ? "warning" : "info"}>{ORIGIN[profile.origin]}</Badge>
        {profile.edited_fields.length > 0 && (
          <span className={styles.muted}>
            You changed {profile.edited_fields.map((f) => FIELD_LABEL[f] ?? f).join(", ")}
            {profile.edited_utc ? ` · ${formatRelative(profile.edited_utc)}` : ""}
          </span>
        )}
        {profile.structure && (
          <span className={styles.muted}>Structure: {profile.structure.replace(/_/g, " ")}
            {profile.narration ? ` · ${profile.narration}` : ""}</span>
        )}
      </div>

      {profile.origin === "none" && (
        <p className={styles.warning} role="note">
          This production does not say what it is about yet. Name its niche and research can run.
        </p>
      )}

      <div className={styles.grid}>
        <label className={styles.field}>
          <span className={styles.label}>Niche</span>
          <input className={styles.input} value={draft.niche} disabled={disabled}
                 onChange={(e) => set("niche", e.target.value)}
                 placeholder="e.g. coffee brewing, focus study, retro game history" />
          <span className={styles.hint}>Who it is for. Steers research and the competitors studied.</span>
        </label>
        <label className={styles.field}>
          <span className={styles.label}>Format</span>
          <input className={styles.input} value={draft.format} disabled={disabled}
                 onChange={(e) => set("format", e.target.value)}
                 placeholder="e.g. a narrated six-minute explainer" />
          <span className={styles.hint}>What kind of video it is. Sharpens the competitor search.</span>
        </label>
        <label className={styles.field}>
          <span className={styles.label}>Audience</span>
          <input className={styles.input} value={draft.audience} disabled={disabled}
                 onChange={(e) => set("audience", e.target.value)}
                 placeholder="Who watches it, and when" />
        </label>
        <label className={styles.field}>
          <span className={styles.label}>Competitor search</span>
          <input className={styles.input} value={draft.search} disabled={disabled}
                 onChange={(e) => set("search", e.target.value)}
                 placeholder="What a viewer would type, comma-separated" />
          <span className={styles.hint}>The YouTube searches competitor analysis studies.</span>
        </label>
        {profile.factual && (
          <label className={`${styles.field} ${styles.wide}`}>
            <span className={styles.label}>Subject</span>
            <input className={styles.input} value={draft.subject} disabled={disabled}
                   onChange={(e) => set("subject", e.target.value)}
                   placeholder="The real-world subject the script states facts about" />
            <span className={styles.hint}>The narration may only state facts sourced for this subject. Correct it if the sources found are off-topic.</span>
          </label>
        )}
      </div>

      <div className={styles.styleBlock}>
        <span className={styles.groupLabel}>Creative style</span>
        <div className={styles.grid}>
          <label className={styles.field}>
            <span className={styles.label}>Look</span>
            <textarea className={styles.textarea} value={draft.visual} disabled={disabled}
                      onChange={(e) => set("visual", e.target.value)}
                      placeholder="Palette, light, materials, movement" />
            <span className={styles.hint}>Feeds the visual direction and every image prompt.</span>
          </label>
          <label className={styles.field}>
            <span className={styles.label}>Sound</span>
            <textarea className={styles.textarea} value={draft.audio} disabled={disabled}
                      onChange={(e) => set("audio", e.target.value)}
                      placeholder="Which layers lead, which support" />
            <span className={styles.hint}>Feeds the sound design.</span>
          </label>
          <label className={`${styles.field} ${styles.wide}`}>
            <span className={styles.label}>Tone</span>
            <input className={styles.input} value={draft.tone} disabled={disabled}
                   onChange={(e) => set("tone", e.target.value)}
                   placeholder="e.g. warm, curious, unhurried" />
          </label>
        </div>
        <Choice label="Pacing" options={PACING} value={draft.pacing} disabled={disabled}
                onChange={(v) => set("pacing", v)} />
        <Choice label="Editing" options={EDITING} value={draft.editing} disabled={disabled}
                onChange={(v) => set("editing", v)} />
      </div>

      <div className={styles.saveRow}>
        <Button variant="primary" size="sm" disabled={disabled || save.isPending || !Object.keys(changes).length}
                onClick={() => save.mutate(changes)}>
          {save.isPending ? "Saving…" : "Save profile"}
        </Button>
        {dirty && Object.keys(changes).length > 0 && (
          <Button variant="ghost" size="sm" onClick={() => { setDraft(saved); setDirty(false); }}>
            Discard changes
          </Button>
        )}
        {profile.shared_concept && (
          <span className={styles.muted}>Saving gives this production its own copy; others are not changed.</span>
        )}
        {save.isError && (
          <span className={styles.error} role="alert">
            {save.error instanceof ApiError ? save.error.message : "Save failed."}
          </span>
        )}
      </div>

      {pending && (pending.force_research || pending.force_creative || pending.changed.length > 0) && (
        <p className={styles.pending} role="status">
          Changed {pending.changed.map((f) => FIELD_LABEL[f] ?? f).join(", ")}. The next Produce
          {pending.force_research ? " researches again," : ""}
          {pending.force_creative ? " rewrites the brief," : ""} re-plans the shots and reuses
          everything that still fits.
        </p>
      )}
    </div>
  );
}

function Choice<T extends string>({ label, options, value, onChange, disabled }: {
  label: string;
  options: { value: T; label: string; hint: string }[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  const current = options.find((o) => o.value === value);
  return (
    <div className={styles.choice} role="radiogroup" aria-label={label}>
      <span className={styles.label}>{label}</span>
      <div className={styles.segments}>
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={o.value === value}
            className={`${styles.segment} ${o.value === value ? styles.segmentOn : ""}`}
            onClick={() => onChange(o.value)}
            disabled={disabled}
            title={o.hint}
          >
            {o.label}
          </button>
        ))}
      </div>
      {current && <span className={styles.hint}>{current.hint}</span>}
    </div>
  );
}
