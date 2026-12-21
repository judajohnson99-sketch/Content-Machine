import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPost } from "../api/client";
import { annotateAsset, getOwnerMedia, setOwnerMedia } from "../api/library";
import { Button } from "./ui/Button";
import { Badge } from "./ui/Badge";
import { SearchIcon } from "./ui/icons";
import type { OwnerMediaRole } from "../types/library";
import styles from "./LicensedMediaPicker.module.css";

interface FoundAsset {
  id: string;
  title: string;
  creator: string;
  thumbnail: string;
  url: string;
  license: string;
  license_url: string;
  foreign_landing_url: string;
  attribution?: string | null;
}

const LICENSE_LABEL: Record<string, string> = { cc0: "CC0", pdm: "Public domain", by: "CC BY" };
const AUDIO_ROLES: { id: OwnerMediaRole; label: string }[] = [
  { id: "music", label: "Music" },
  { id: "ambience", label: "Ambience" },
  { id: "sfx", label: "Sound effects" },
];

// Openly-licensed media, brought straight into this production. The index's
// licence is a lead, not a clearance: using a result means the creator opens
// its source, confirms the terms there allow commercial use, and says what it
// shows - those claims are theirs, recorded on the library asset, and the
// production uses it only after they are made.
export function LicensedMediaPicker({ videoId, initialQuery = "", disabled }: { videoId: string; initialQuery?: string; disabled?: boolean }) {
  const [query, setQuery] = useState(initialQuery);
  const [kind, setKind] = useState<"image" | "audio">("image");
  const [resultKind, setResultKind] = useState<"image" | "audio">("image");
  const [used, setUsed] = useState<Record<string, OwnerMediaRole>>({});
  const search = useMutation({
    mutationFn: () => apiGet<{ assets: FoundAsset[] }>(`/library/discover/?${new URLSearchParams({ query, kind })}`),
    onSuccess: () => setResultKind(kind),
  });

  return (
    <section className={styles.picker} aria-label="Licensed media">
      <form className={styles.form} onSubmit={(e) => { e.preventDefault(); if (query.trim()) search.mutate(); }}>
        <label className={styles.search}>
          <SearchIcon width={16} height={16} />
          <input aria-label="Describe the media you need" placeholder="Rain on a window at night, soft piano…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <select className={styles.select} aria-label="Media type" value={kind} onChange={(e) => setKind(e.target.value as "image" | "audio")}>
          <option value="image">Pictures</option>
          <option value="audio">Music & sound</option>
        </select>
        <Button type="submit" variant="secondary" disabled={search.isPending || !query.trim()}>
          {search.isPending ? "Searching…" : "Search"}
        </Button>
      </form>
      <p className={styles.note}>Free CC0, public-domain and CC BY media via Openverse. Nothing is used until you confirm its licence at the source.</p>
      {search.isError && <p role="alert" className={styles.error}>{(search.error as Error).message}</p>}
      {search.isSuccess && search.data.assets.length === 0 && <p className={styles.muted}>No matches. Try a broader description.</p>}
      {search.data && search.data.assets.length > 0 && (
        <div className={styles.grid}>
          {search.data.assets.map((asset) => (
            <ResultCard
              key={asset.id}
              videoId={videoId}
              asset={asset}
              kind={resultKind}
              usedAs={used[asset.id]}
              disabled={disabled}
              onUsed={(role) => setUsed((u) => ({ ...u, [asset.id]: role }))}
            />
          ))}
        </div>
      )}
    </section>
  );
}

function ResultCard({ videoId, asset, kind, usedAs, disabled, onUsed }: {
  videoId: string; asset: FoundAsset; kind: "image" | "audio"; usedAs?: OwnerMediaRole; disabled?: boolean;
  onUsed: (role: OwnerMediaRole) => void;
}) {
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [role, setRole] = useState<OwnerMediaRole>(kind === "image" ? "visuals" : "ambience");
  const [shows, setShows] = useState(asset.title || "");
  const [checked, setChecked] = useState(false);
  const attribution = asset.attribution || `${asset.title || "Untitled"} by ${asset.creator || "unknown"} (${asset.license_url})`;

  const use = useMutation({
    mutationFn: async () => {
      // 1. Bring the bytes into the library (licence evidence kept, still unconfirmed).
      const imported = await apiPost<{ id: string; tags?: string[] }>("/library/discover/", { id: asset.id, kind });
      // 2. The creator's own claims: what it shows, and that the source's terms allow commercial use.
      await annotateAsset(imported.id, {
        description: shows.trim(),
        source: asset.foreign_landing_url,
        tags: (imported.tags ?? []).filter((t) => t.trim() && t.length <= 80).slice(0, 20),
        origin: "unknown",
        rights: {
          source: asset.foreign_landing_url,
          license: asset.license_url,
          commercial_use: true,
          creator: asset.creator || null,
          evidence: `Licence (${LICENSE_LABEL[asset.license] ?? asset.license}) confirmed by the creator at ${asset.foreign_landing_url} on ${new Date().toISOString().slice(0, 10)}; Openverse record ${asset.id}`,
          attribution_required: asset.license === "by",
          attribution_text: asset.license === "by" ? attribution : null,
        },
      });
      // 3. Add it to this production's role, after whatever is already chosen.
      const current = await getOwnerMedia(videoId);
      const ids = (current.roles[role]?.entries ?? []).map((e) => e.asset_id);
      return setOwnerMedia(videoId, { [role]: [...ids.filter((id) => id !== imported.id), imported.id] });
    },
    onSuccess: () => {
      setConfirming(false);
      onUsed(role);
      for (const key of ["owner-media", "sourcing", "project-status"]) {
        queryClient.invalidateQueries({ queryKey: [key, videoId] });
      }
      queryClient.invalidateQueries({ queryKey: ["library"] });
    },
  });

  return (
    <article className={`${styles.card} ${usedAs ? styles.cardUsed : ""}`}>
      {kind === "image" ? (
        <img className={styles.thumb} src={asset.thumbnail || asset.url} alt={asset.title} loading="lazy" referrerPolicy="no-referrer" />
      ) : (
        <audio className={styles.audio} controls preload="none" src={asset.url} />
      )}
      <div className={styles.cardBody}>
        <h3 className={styles.cardTitle}>{asset.title || "Untitled"}</h3>
        <p className={styles.cardMeta}>
          {asset.creator || "Creator not listed"} · <Badge tone={asset.license === "by" ? "warning" : "success"}>{LICENSE_LABEL[asset.license] ?? asset.license}</Badge>
        </p>
        {usedAs ? (
          <p className={styles.ok}>In this production as {usedAs === "visuals" ? "pictures" : usedAs}.</p>
        ) : !confirming ? (
          <div className={styles.cardActions}>
            <a href={asset.foreign_landing_url} target="_blank" rel="noreferrer" className={styles.link}>Source ↗</a>
            <Button size="sm" variant="secondary" onClick={() => setConfirming(true)} disabled={disabled}>Use in this film</Button>
          </div>
        ) : (
          <form className={styles.confirm} onSubmit={(e) => { e.preventDefault(); if (checked && shows.trim()) use.mutate(); }}>
            {kind === "audio" && (
              <label className={styles.field}>
                <span>Use as</span>
                <select className={styles.select} value={role} onChange={(e) => setRole(e.target.value as OwnerMediaRole)}>
                  {AUDIO_ROLES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
                </select>
              </label>
            )}
            <label className={styles.field}>
              <span>What it shows / sounds like</span>
              <input className={styles.input} value={shows} onChange={(e) => setShows(e.target.value)} required />
            </label>
            <label className={styles.check}>
              <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
              <span>
                I opened the <a href={asset.foreign_landing_url} target="_blank" rel="noreferrer">source page</a> and its
                licence ({LICENSE_LABEL[asset.license] ?? asset.license}) allows commercial use
                {asset.license === "by" ? "; the credit below goes in the description" : ""}.
              </span>
            </label>
            {asset.license === "by" && <p className={styles.attribution}>{attribution}</p>}
            <div className={styles.cardActions}>
              <Button size="sm" variant="ghost" onClick={() => setConfirming(false)} disabled={use.isPending}>Cancel</Button>
              <Button size="sm" type="submit" variant="primary" disabled={!checked || !shows.trim() || use.isPending}>
                {use.isPending ? "Adding…" : "Confirm & use"}
              </Button>
            </div>
            {use.isError && <p role="alert" className={styles.error}>{(use.error as Error).message}</p>}
          </form>
        )}
      </div>
    </article>
  );
}
