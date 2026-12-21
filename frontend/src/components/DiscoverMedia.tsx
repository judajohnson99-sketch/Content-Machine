import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPost } from "../api/client";
import { Button } from "./ui/Button";
import { SearchIcon } from "./ui/icons";
import styles from "./DiscoverMedia.module.css";

interface FoundAsset { id: string; title: string; creator: string; thumbnail: string; url: string; license: string; license_url: string; foreign_landing_url: string }

// Openly-licensed media from outside the studio. Importing records the
// source and licence the provider states; it is the creator who confirms
// those terms before the asset can be used in a film.
export function DiscoverMedia({ initialQuery = "" }: { initialQuery?: string }) {
  const client = useQueryClient();
  const [query, setQuery] = useState(initialQuery);
  const [kind, setKind] = useState("image");
  const [resultKind, setResultKind] = useState("image");
  const [imported, setImported] = useState<string[]>([]);
  const search = useMutation({ mutationFn: () => apiGet<{ assets: FoundAsset[] }>(`/library/discover/?${new URLSearchParams({ query, kind })}`), onSuccess: () => setResultKind(kind) });
  const importer = useMutation({
    mutationFn: (id: string) => apiPost("/library/discover/", { id, kind: resultKind }),
    onSuccess: (_, id) => {
      setImported((list) => [...list, id]);
      client.invalidateQueries({ queryKey: ["library"] });
    },
  });
  return (
    <section className={styles.discovery} aria-label="Discover external media">
      <div className={styles.intro}>
        <h2 className={styles.title}>Find the missing piece</h2>
        <p className={styles.lede}>Openly-licensed pictures and sound. Check the original source and its terms before using anything in a film.</p>
      </div>
      <form className={styles.form} onSubmit={(e) => { e.preventDefault(); search.mutate(); }}>
        <label className={styles.search}>
          <SearchIcon width={16} height={16} />
          <input aria-label="Describe external media" placeholder="Moonlit forest, gentle rain, quiet piano…" value={query} onChange={(e) => setQuery(e.target.value)} required />
        </label>
        <select className={styles.select} aria-label="External media type" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="image">Images</option>
          <option value="audio">Music, ambience & effects</option>
        </select>
        <Button type="submit" variant="primary" disabled={search.isPending}>{search.isPending ? "Searching…" : "Find media"}</Button>
      </form>
      {(search.isError || importer.isError) && <p role="alert" className={styles.error}>{(search.error || importer.error)?.message}</p>}
      {importer.isSuccess && <p role="status" className={styles.ok}>Added to your library. Confirm its licence in the details to make it usable.</p>}
      {search.isSuccess && search.data.assets.length === 0 && <p className={styles.muted}>No matches. Try a broader description.</p>}
      {search.data && search.data.assets.length > 0 && (
        <div className={styles.grid}>
          {search.data.assets.map((asset) => (
            <article key={asset.id} className={styles.card}>
              {resultKind === "image" && <img className={styles.thumb} src={asset.thumbnail} alt={asset.title} loading="lazy" referrerPolicy="no-referrer" />}
              {resultKind === "audio" && <audio className={styles.audio} controls preload="none" src={asset.url} />}
              <h3 className={styles.cardTitle}>{asset.title || "Untitled"}</h3>
              <p className={styles.cardMeta}>{asset.creator || "Creator not listed"} · {asset.license.toUpperCase()}</p>
              <div className={styles.cardActions}>
                <a href={asset.foreign_landing_url} target="_blank" rel="noreferrer" className={styles.link}>Source & licence ↗</a>
                <Button size="sm" onClick={() => importer.mutate(asset.id)} disabled={importer.isPending || imported.includes(asset.id)}>
                  {imported.includes(asset.id) ? "Imported" : "Import"}
                </Button>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
