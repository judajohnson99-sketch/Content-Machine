import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  analyzeAsset, libraryConnections, libraryFileUrl, listLibrary, retrieveAsset, setOwnerMedia,
} from "../../api/library";
import { listProjects } from "../../api/projects";
import { AnnotationForm, ScanFolder } from "../../components/OwnMediaPanel";
import { DiscoverMedia } from "../../components/DiscoverMedia";
import { MediaDialog } from "../../components/MediaDialog";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { EmptyState, ErrorState } from "../../components/ui/States";
import { CheckIcon, ImageIcon, MusicIcon, SearchIcon, SparkIcon, VideoIcon, XIcon } from "../../components/ui/icons";
import { ROLE_LABEL, type LibraryAsset, type MediaKind, type OwnerMediaRole } from "../../types/library";
import styles from "./LibraryPage.module.css";

type Tab = "library" | "discover";
type Origin = "" | "owner" | "generated" | "sourced";
type Readiness = "" | "ready" | "attention";

const PAGE = 48;

const KINDS: { id: MediaKind | ""; label: string }[] = [
  { id: "", label: "Everything" },
  { id: "image", label: "Images" },
  { id: "video", label: "Video" },
  { id: "audio", label: "Sound" },
];

const ORIGINS: { id: Origin; label: string }[] = [
  { id: "", label: "Any source" },
  { id: "owner", label: "Mine" },
  { id: "generated", label: "Generated" },
  { id: "sourced", label: "Sourced" },
];

function originMatches(asset: LibraryAsset, origin: Origin): boolean {
  if (!origin) return true;
  if (origin === "sourced") return asset.origin !== "owner" && asset.origin !== "generated";
  return asset.origin === origin;
}

function duration(seconds: number | null | undefined): string | null {
  if (seconds == null || !Number.isFinite(seconds)) return null;
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole}s`;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function stateOf(asset: LibraryAsset): { label: string; tone: "success" | "warning" | "danger" | "neutral" } {
  if (asset.state === "ready" && asset.selectable) return { label: "Ready", tone: "success" };
  if (asset.state === "unavailable") return { label: "On your computer", tone: "neutral" };
  if (asset.state === "processing") return { label: "Processing", tone: "neutral" };
  return { label: "Needs details", tone: "warning" };
}

// The library: everything the studio can put in a film - your own media,
// what was generated for past productions, and what was sourced under an
// open licence - browsable by eye and ear, with the rights and readiness of
// each piece one click away. Choosing media for a production is a selection
// here plus one decision about which role it plays.
export function LibraryPage() {
  const client = useQueryClient();
  const [params] = useSearchParams();
  const [tab, setTab] = useState<Tab>("library");
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [kind, setKind] = useState<MediaKind | "">("");
  const [origin, setOrigin] = useState<Origin>("");
  const [readiness, setReadiness] = useState<Readiness>("");
  const [limit, setLimit] = useState(PAGE);
  const [inspecting, setInspecting] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [production, setProduction] = useState(params.get("project") ?? "");
  const [role, setRole] = useState<OwnerMediaRole>("visuals");
  const [notice, setNotice] = useState("");

  // Search is meaning-based on the server; don't ask on every keystroke.
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query), 250);
    return () => clearTimeout(t);
  }, [query]);
  useEffect(() => setLimit(PAGE), [debounced, kind, origin, readiness]);

  const library = useQuery({
    queryKey: ["library", debounced, kind],
    queryFn: () => listLibrary({ query: debounced, kind: kind || undefined }),
    refetchInterval: 30_000,
  });
  const connections = useQuery({ queryKey: ["library-connections"], queryFn: libraryConnections, refetchInterval: 8_000 });
  const projects = useQuery({ queryKey: ["projects"], queryFn: listProjects });
  const refresh = () => client.invalidateQueries({ queryKey: ["library"] });

  const assign = useMutation({
    mutationFn: () => setOwnerMedia(production, { [role]: selected }),
    onSuccess: () => {
      setNotice(`${selected.length} item${selected.length === 1 ? "" : "s"} set as ${ROLE_LABEL[role].toLowerCase()}. Produce the film to use them.`);
      client.invalidateQueries({ queryKey: ["owner-media", production] });
    },
  });

  const all = useMemo(() => library.data?.assets ?? [], [library.data]);
  const assets = useMemo(
    () =>
      all.filter(
        (a) =>
          originMatches(a, origin) &&
          (!readiness || (readiness === "ready" ? a.selectable : !a.selectable)),
      ),
    [all, origin, readiness],
  );
  const counts = useMemo(() => {
    const scoped = all.filter((a) => originMatches(a, origin));
    return { ready: scoped.filter((a) => a.selectable).length, attention: scoped.filter((a) => !a.selectable).length };
  }, [all, origin]);
  const inspected = all.find((a) => a.id === inspecting) ?? null;
  const online = connections.data?.sources.filter((s) => s.state === "ONLINE") ?? [];

  const toggle = (id: string) => {
    setNotice("");
    setSelected((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]));
  };

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <p className={styles.eyebrow}>Library</p>
          <h1 className={styles.title}>Pictures, footage <em>&amp;</em> sound</h1>
          <p className={styles.lede}>
            Everything that can go into a film, with where it came from and whether you may use it.
          </p>
        </div>
        <div className={styles.headerActions}>
          <ScanFolder onScanned={refresh} />
          <Link to="/system/image-lab" className={styles.ghostLink}>
            <SparkIcon width={15} height={15} /> Create images
          </Link>
        </div>
      </header>

      <div className={styles.tabs} role="tablist" aria-label="Library view">
        <button type="button" role="tab" aria-selected={tab === "library"} className={`${styles.tab} ${tab === "library" ? styles.tabActive : ""}`} onClick={() => setTab("library")}>
          Your library {library.data && <span className={styles.tabCount}>{all.length}</span>}
        </button>
        <button type="button" role="tab" aria-selected={tab === "discover"} className={`${styles.tab} ${tab === "discover" ? styles.tabActive : ""}`} onClick={() => setTab("discover")}>
          Discover openly-licensed media
        </button>
        <span className={styles.sources} title={connections.data?.sources.map((s) => `${s.name}: ${s.detail ?? s.state}`).join("\n")}>
          <span className={`${styles.sourceDot} ${online.length ? styles.sourceDotOn : ""}`} aria-hidden="true" />
          {connections.isError
            ? "Couldn't check your computer"
            : online.length
              ? `${online.map((s) => s.name).join(", ")} connected`
              : connections.data?.sources.length
                ? "Your computer is offline - its media waits safely"
                : "No computer connected"}
        </span>
      </div>

      {tab === "discover" && <DiscoverMedia initialQuery={query} />}

      {tab === "library" && (
        <>
          <div className={styles.toolbar}>
            <label className={styles.search}>
              <SearchIcon width={16} height={16} />
              <input
                type="search"
                aria-label="Search media"
                placeholder="Describe the scene or sound you need…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            <div className={styles.segment} role="group" aria-label="Media type">
              {KINDS.map((k) => (
                <button key={k.id || "all"} type="button" aria-pressed={kind === k.id} className={`${styles.segmentItem} ${kind === k.id ? styles.segmentActive : ""}`} onClick={() => setKind(k.id)}>
                  {k.label}
                </button>
              ))}
            </div>
            <select className={styles.select} aria-label="Media source" value={origin} onChange={(e) => setOrigin(e.target.value as Origin)}>
              {ORIGINS.map((o) => <option key={o.id || "any"} value={o.id}>{o.label}</option>)}
            </select>
            <div className={styles.segment} role="group" aria-label="Readiness">
              <button type="button" aria-pressed={readiness === "ready"} className={`${styles.segmentItem} ${readiness === "ready" ? styles.segmentActive : ""}`} onClick={() => setReadiness(readiness === "ready" ? "" : "ready")}>
                Ready <span className={styles.segmentCount}>{counts.ready}</span>
              </button>
              <button type="button" aria-pressed={readiness === "attention"} className={`${styles.segmentItem} ${readiness === "attention" ? styles.segmentActive : ""}`} onClick={() => setReadiness(readiness === "attention" ? "" : "attention")}>
                Needs details <span className={styles.segmentCount}>{counts.attention}</span>
              </button>
            </div>
          </div>

          {notice && (
            <p className={styles.notice} role="status">
              {notice}{" "}
              {assign.isSuccess && <Link to={`/projects/${production}?step=assets`}>Open the production →</Link>}
            </p>
          )}
          {assign.isError && <ErrorState compact title="Couldn't assign that media" description={assign.error.message} />}

          {library.isLoading && (
            <div className={styles.grid} aria-hidden="true">
              {Array.from({ length: 12 }).map((_, i) => <div key={i} className={styles.skeleton} />)}
            </div>
          )}
          {library.isError && (
            <ErrorState title="Couldn't load your media" description={library.error.message} action={<Button onClick={() => library.refetch()}>Retry</Button>} />
          )}
          {library.data && assets.length === 0 && (
            <EmptyState
              title={query ? "Nothing matches that" : "Nothing here yet"}
              description={query ? "Descriptions, tags and analysed content are searched - try describing it differently." : "Catalog a folder of your own media, discover openly-licensed media, or create images in the Image lab."}
            />
          )}

          {assets.length > 0 && (
            <ul className={styles.grid}>
              {assets.slice(0, limit).map((asset, i) => (
                <MediaTile
                  key={asset.id}
                  asset={asset}
                  index={i}
                  selected={selected.includes(asset.id)}
                  onToggle={() => toggle(asset.id)}
                  onOpen={() => setInspecting(asset.id)}
                />
              ))}
            </ul>
          )}
          {assets.length > limit && (
            <div className={styles.more}>
              <Button onClick={() => setLimit((l) => l + PAGE)}>Show more · {assets.length - limit} left</Button>
            </div>
          )}
        </>
      )}

      {inspected && (
        <Inspector
          asset={inspected}
          selected={selected.includes(inspected.id)}
          onToggle={() => toggle(inspected.id)}
          onClose={() => setInspecting(null)}
          onChanged={refresh}
          transfer={connections.data?.transfers.find((t) => t.request.asset_ids.includes(inspected.id) && t.request.mode === "source")}
          analysisAvailable={inspected.kind === "audio" ? !!connections.data?.audio_analysis_available : !!connections.data?.visual_analysis_available}
        />
      )}

      {selected.length > 0 && (
        <div className={styles.selection} role="region" aria-label="Selection">
          <span className={styles.selectionCount}>{selected.length} selected</span>
          <select aria-label="Target production" className={styles.select} value={production} onChange={(e) => setProduction(e.target.value)}>
            <option value="">Choose a production…</option>
            {projects.data?.filter((p) => !p.archived).map((p) => <option key={p.video_id} value={p.video_id}>{p.selected_title || p.video_id}</option>)}
          </select>
          <select aria-label="Assign media role" className={styles.select} value={role} onChange={(e) => setRole(e.target.value as OwnerMediaRole)}>
            {Object.entries(ROLE_LABEL).map(([id, label]) => <option key={id} value={id}>as {label.toLowerCase()}</option>)}
          </select>
          <Button variant="primary" disabled={!production || assign.isPending} onClick={() => assign.mutate()}>
            {assign.isPending ? "Saving…" : "Use in production"}
          </Button>
          <Button variant="ghost" onClick={() => setSelected([])}>Clear</Button>
        </div>
      )}
    </div>
  );
}

function KindIcon({ kind }: { kind: MediaKind | null }) {
  if (kind === "audio") return <MusicIcon width={14} height={14} />;
  if (kind === "video") return <VideoIcon width={14} height={14} />;
  return <ImageIcon width={14} height={14} />;
}

function MediaTile({ asset, index, selected, onToggle, onOpen }: { asset: LibraryAsset; index: number; selected: boolean; onToggle: () => void; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  const url = libraryFileUrl(asset.id);
  const showsImage = (asset.kind === "image" || asset.preview_kind === "image") && (asset.available || asset.preview_available) && !failed;
  const state = stateOf(asset);
  const length = duration(asset.technical.duration_seconds);
  return (
    <li className={`${styles.tile} ${selected ? styles.tileSelected : ""}`} style={{ animationDelay: `${Math.min(index, 16) * 20}ms` }}>
      <button type="button" className={styles.tileMedia} onClick={onOpen} aria-label={`Inspect ${asset.description || asset.filename}`}>
        {showsImage ? (
          <img src={url} alt="" loading="lazy" onError={() => setFailed(true)} />
        ) : asset.kind === "video" && asset.available && !failed ? (
          <video src={url} muted preload="metadata" onError={() => setFailed(true)} />
        ) : (
          <span className={`${styles.tilePlaceholder} ${asset.kind === "audio" ? styles.tileAudio : ""}`}>
            <KindIcon kind={asset.kind} />
            {asset.kind === "audio" && <Waveform seed={asset.id} />}
          </span>
        )}
        <span className={styles.tileKind}><KindIcon kind={asset.kind} />{length && asset.kind !== "image" ? length : null}</span>
        {state.tone !== "success" && <span className={`${styles.tileState} ${styles[`state_${state.tone}`]}`}>{state.label}</span>}
      </button>
      <button
        type="button"
        className={styles.tileCheck}
        onClick={onToggle}
        disabled={!asset.selectable}
        aria-pressed={selected}
        aria-label={selected ? "Remove from selection" : "Add to selection"}
        title={asset.selectable ? undefined : asset.problems.join("; ")}
      >
        {selected && <CheckIcon width={13} height={13} />}
      </button>
      <span className={styles.tileCaption}>
        {asset.description || <span className={styles.undescribed}>{asset.filename || "Not described yet"}</span>}
      </span>
    </li>
  );
}

// A deterministic decorative waveform so sound tiles can be told apart at a
// glance. It is ornament, not analysis - the real waveform is in the player.
function Waveform({ seed }: { seed: string }) {
  const bars = useMemo(() => {
    const out: number[] = [];
    for (let i = 0; i < 28; i++) {
      const c = seed.charCodeAt(i % seed.length) ?? 0;
      out.push(18 + ((c * (i + 7)) % 64));
    }
    return out;
  }, [seed]);
  return (
    <span className={styles.wave} aria-hidden="true">
      {bars.map((h, i) => <span key={i} style={{ height: `${h}%` }} />)}
    </span>
  );
}

function Inspector({
  asset, selected, onToggle, onClose, onChanged, transfer, analysisAvailable,
}: {
  asset: LibraryAsset;
  selected: boolean;
  onToggle: () => void;
  onClose: () => void;
  onChanged: () => void;
  transfer?: { state: string; message: string };
  analysisAvailable: boolean;
}) {
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [zoom, setZoom] = useState(false);
  const panel = useRef<HTMLElement>(null);
  const url = libraryFileUrl(asset.id);
  const state = stateOf(asset);
  const analyze = useMutation({ mutationFn: () => analyzeAsset(asset.id), onSuccess: onChanged });
  const retrieve = useMutation({
    mutationFn: () => retrieveAsset(asset.id),
    onSuccess: () => client.invalidateQueries({ queryKey: ["library-connections"] }),
  });
  const pending = transfer && ["WAITING", "TRANSFERRING"].includes(transfer.state);
  const viewable = asset.available || asset.preview_available;

  useEffect(() => {
    setEditing(false);
    panel.current?.focus();
  }, [asset.id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !zoom && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, zoom]);

  const t = asset.technical;
  const facts: [string, string | null][] = [
    ["Type", asset.kind],
    ["Size", t.width && t.height ? `${t.width} × ${t.height}` : null],
    ["Length", duration(t.duration_seconds)],
    ["File", t.bytes ? `${(t.bytes / 1_048_576).toFixed(1)} MB` : null],
    ["Codec", t.video_codec || t.audio_codec],
    ["Source", asset.source || null],
    ["Name", asset.filename || null],
  ];

  return (
    <>
      <div className={styles.inspectorBackdrop} onClick={onClose} aria-hidden="true" />
      <aside className={styles.inspector} aria-label="Media details" ref={panel} tabIndex={-1}>
        <header className={styles.inspectorHead}>
          <Badge tone={state.tone}>{state.label}</Badge>
          <button type="button" className={styles.close} onClick={onClose} aria-label="Close details"><XIcon /></button>
        </header>

        <div className={styles.inspectorMedia}>
          {viewable && (asset.kind === "image" || asset.preview_kind === "image") && (
            <button type="button" className={styles.zoom} onClick={() => setZoom(true)} aria-label="View full size">
              <img src={url} alt={asset.description || asset.filename} />
            </button>
          )}
          {asset.available && asset.kind === "video" && asset.preview_kind !== "image" && <video src={url} controls muted preload="metadata" />}
          {viewable && asset.kind === "audio" && (
            <div className={styles.inspectorAudio}>
              <Waveform seed={asset.id} />
              <audio controls preload="metadata" src={url} />
            </div>
          )}
          {!viewable && <p className={styles.inspectorMissing}>The file lives on your computer. Retrieve it to preview and use it here.</p>}
        </div>

        <h2 className={styles.inspectorTitle}>{asset.description || <span className={styles.undescribed}>Not described yet</span>}</h2>
        {asset.tags.length > 0 && (
          <div className={styles.tags}>{asset.tags.map((tag) => <span key={tag} className={styles.tag}>{tag}</span>)}</div>
        )}

        <div className={styles.inspectorActions}>
          <Button variant={selected ? "success" : "primary"} onClick={onToggle} disabled={!asset.selectable} aria-pressed={selected}>
            {selected ? <><CheckIcon width={14} height={14} /> Selected</> : "Select"}
          </Button>
          <Button variant="secondary" onClick={() => setEditing((v) => !v)} aria-expanded={editing}>
            {asset.selectable ? "Edit details" : "Add details & rights"}
          </Button>
        </div>

        {asset.problems.length > 0 && (
          <ul className={styles.problems}>
            {asset.problems.map((p) => <li key={p}>{p}</li>)}
          </ul>
        )}

        {editing && <AnnotationForm asset={asset} onAnnotated={() => { setEditing(false); onChanged(); }} />}

        <section className={styles.inspectorSection}>
          <h3>Rights</h3>
          {asset.rights ? (
            <dl className={styles.facts}>
              <div><dt>Licence</dt><dd>{asset.rights.license || "not recorded"}</dd></div>
              <div><dt>Commercial use</dt><dd className={asset.rights.commercial_use ? styles.yes : styles.no}>{asset.rights.commercial_use ? "Allowed" : "Not cleared"}</dd></div>
              {asset.rights.source && <div><dt>Holder</dt><dd>{asset.rights.source}</dd></div>}
              {asset.rights.attribution_required && <div><dt>Attribution</dt><dd>{asset.rights.attribution_text || "required"}</dd></div>}
              {asset.rights.evidence && <div><dt>Evidence</dt><dd>{asset.rights.evidence}</dd></div>}
            </dl>
          ) : (
            <p className={styles.muted}>No rights recorded. It can't be used in a film until they are.</p>
          )}
        </section>

        <section className={styles.inspectorSection}>
          <h3>File</h3>
          <dl className={styles.facts}>
            {facts.filter(([, v]) => v).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
          </dl>
        </section>

        <section className={styles.inspectorSection}>
          <h3>Content analysis</h3>
          {asset.analysis?.available ? (
            <p className={styles.muted}>Analysed{asset.analysis.model ? ` with ${asset.analysis.model}` : ""} - search matches what it shows or sounds like.</p>
          ) : asset.available ? (
            <>
              <p className={styles.muted}>{analysisAvailable ? "Analyse it so search can match it by what it shows or sounds like." : "Local analysis for this media type isn't installed on this host."}</p>
              {analysisAvailable && (
                <Button size="sm" onClick={() => analyze.mutate()} disabled={analyze.isPending}>{analyze.isPending ? "Analysing…" : "Analyse content"}</Button>
              )}
              {analyze.isError && <p role="alert" className={styles.error}>{analyze.error.message}</p>}
            </>
          ) : (
            <p className={styles.muted}>Available once the file is here.</p>
          )}
        </section>

        {!asset.available && (
          <section className={styles.inspectorSection}>
            <h3>On your computer</h3>
            <p className={styles.muted}>{transfer?.message || "This file is on your connected computer."}</p>
            <Button size="sm" disabled={!!pending || retrieve.isPending} onClick={() => retrieve.mutate()}>
              {pending ? "Retrieving…" : transfer?.state === "FAILED" ? "Retry retrieval" : "Retrieve from computer"}
            </Button>
            {retrieve.isError && <p role="alert" className={styles.error}>{retrieve.error.message}</p>}
          </section>
        )}
      </aside>
      {zoom && (
        <MediaDialog title={asset.description || asset.filename} onClose={() => setZoom(false)}>
          <img src={url} alt={asset.description || asset.filename} />
        </MediaDialog>
      )}
    </>
  );
}
