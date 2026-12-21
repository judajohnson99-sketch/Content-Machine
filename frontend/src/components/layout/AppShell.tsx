import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import styles from "./AppShell.module.css";
import { getReadiness, listRecentRuns } from "../../api/system";
import { getIdentity, logout } from "../../api/auth";
import { listProjects } from "../../api/projects";
import { fileUrl } from "../../api/assets";
import { gpuStateLabel, statusTone, type Tone } from "../../lib/statusTokens";
import type { ProviderLink } from "../../types/system";
import { isReviewable } from "../../lib/projectStatus";
import {
  CheckCircleIcon, CollapseIcon, FilmIcon, GpuIcon, HomeIcon, ImageIcon, PlusIcon, SearchIcon, SparkIcon, WaveIcon, XIcon,
} from "../ui/icons";

interface NavItem {
  to: string;
  label: string;
  icon: ReactNode;
  count?: number;
}

const COLLAPSE_KEY = "cm.sidebar.collapsed";

// The studio frame: a quiet rail on the left that holds where you can go,
// the few productions you are actually working on, and whether the studio's
// machinery is available. Everything else belongs to the page.
export function AppShell({ children }: { children: ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(COLLAPSE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const location = useLocation();

  useEffect(() => {
    try {
      localStorage.setItem(COLLAPSE_KEY, collapsed ? "1" : "0");
    } catch {
      /* private mode: preference is not persisted, that's fine */
    }
  }, [collapsed]);

  // Close the mobile drawer on navigation.
  useEffect(() => setMenuOpen(false), [location.pathname]);

  const readiness = useQuery({ queryKey: ["readiness"], queryFn: getReadiness, refetchInterval: 30_000 });
  const activity = useQuery({ queryKey: ["recent-runs"], queryFn: listRecentRuns, refetchInterval: 10_000 });
  const projects = useQuery({ queryKey: ["projects"], queryFn: listProjects, refetchInterval: 20_000 });
  const identity = useQuery({ queryKey: ["identity"], queryFn: getIdentity, retry: false, staleTime: Infinity });

  const queryClient = useQueryClient();
  const signOut = useMutation({
    mutationFn: logout,
    // Clearing the cache is the point: the next render has no identity, so
    // AuthGate shows the sign-in screen instead of stale project data.
    onSuccess: () => queryClient.clear(),
  });

  const active = useMemo(() => activity.data?.active ?? [], [activity.data]);
  const reviewCount = (projects.data ?? []).filter((p) => !p.archived && isReviewable(p.overall_status)).length;

  // The productions you are working on: anything running first, then the
  // newest. Four is a working set; the Studio page is the catalogue.
  const recent = useMemo(() => {
    const running = new Set(active.map((r) => r.video_id));
    return [...(projects.data ?? [])]
      .filter((p) => !p.archived)
      .sort((a, b) => {
        const ra = running.has(a.video_id) ? 1 : 0;
        const rb = running.has(b.video_id) ? 1 : 0;
        if (ra !== rb) return rb - ra;
        return (a.created_utc ?? "") < (b.created_utc ?? "") ? 1 : -1;
      })
      .slice(0, 4);
  }, [projects.data, active]);

  const nav: NavItem[] = [
    { to: "/", label: "Studio", icon: <HomeIcon /> },
    { to: "/media", label: "Library", icon: <ImageIcon /> },
    { to: "/review", label: "Review", icon: <CheckCircleIcon />, count: reviewCount },
  ];

  const gpu = readiness.data?.depicted_imagery;
  const narration = readiness.data?.narration;
  const chain = readiness.data?.search_chain;
  const webResearch = chain ? chain.some((c) => c.ready && c.name !== "wikipedia") : undefined;
  const spend = readiness.data?.spend;
  const queue = readiness.data?.remote_gpu.queue;

  // Studio availability, in the creator's words. Each light is derived from
  // the host's own readiness report - never assumed green.
  const lights: { key: string; name: string; value: string; tone: Tone; detail: string; icon: ReactNode }[] = [
    {
      key: "imagery", name: "Imagery", icon: <GpuIcon width={14} height={14} />,
      value: gpu ? gpuStateLabel(gpu.state) : "…",
      tone: gpu ? statusTone(gpu.state) : "neutral",
      detail: gpu?.detail ?? "Loading readiness…",
    },
    {
      key: "queue", name: "Render queue", icon: <SparkIcon width={14} height={14} />,
      value: queue ? `${queue.running} rendering · ${queue.queued} waiting` : "…",
      tone: queue?.running ? "info" : "neutral",
      detail: readiness.data?.remote_gpu.detail ?? "",
    },
    {
      // Green only when a web/YouTube source can answer; an encyclopedia
      // alone gives background, not competitor research.
      key: "research", name: "Research", icon: <SearchIcon width={14} height={14} />,
      value: readiness.data ? (readiness.data.search_available ? readiness.data.search_provider ?? "available" : "no provider") : "…",
      tone: !readiness.data?.search_available ? "warning" : webResearch === false ? "warning" : "success",
      detail: readiness.data?.search_available
        ? webResearch === false
          ? "Only reference research (Wikipedia) is available. Add a Brave or YouTube key, or a SearXNG instance, for competitor research."
          : `Research runs through ${readiness.data.search_provider}.`
        : "No research provider is configured on this host.",
    },
    {
      // Derived, never assumed: this light was once a hardcoded green
      // "synth · piper" that stayed green on a host with no voice model.
      key: "narration", name: "Narration", icon: <WaveIcon width={14} height={14} />,
      value: narration ? (narration.available ? narration.engine : "unavailable") : "…",
      tone: narration?.available ? "success" : "neutral",
      detail: narration?.detail ?? "Loading readiness…",
    },
  ];

  return (
    <div className={`${styles.shell} ${collapsed ? styles.shellCollapsed : ""}`}>
      <header className={styles.topbar}>
        <button
          type="button"
          className={styles.menuButton}
          onClick={() => setMenuOpen((v) => !v)}
          aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={menuOpen}
        >
          {menuOpen ? <XIcon /> : (
            <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
              <path d="M3 6h14M3 10h14M3 14h9" />
            </svg>
          )}
        </button>
        <BrandMark />
        <Link to="/projects/new" className={styles.topbarNew} aria-label="New production">
          <PlusIcon width={16} height={16} />
        </Link>
      </header>

      {menuOpen && <div className={styles.backdrop} onClick={() => setMenuOpen(false)} aria-hidden="true" />}

      <nav className={`${styles.sidebar} ${menuOpen ? styles.sidebarOpen : ""}`} aria-label="Primary">
        <div className={styles.sidebarTop}>
          <BrandMark collapsed={collapsed} />
          <button
            type="button"
            className={styles.collapseButton}
            onClick={() => setCollapsed((v) => !v)}
            aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
            title={collapsed ? "Expand navigation" : "Collapse navigation"}
          >
            <CollapseIcon />
          </button>
        </div>

        <NavLink
          to="/projects/new"
          className={({ isActive }) => `${styles.newButton} ${isActive ? styles.newButtonActive : ""}`}
          title={collapsed ? "New production" : undefined}
        >
          <PlusIcon width={16} height={16} />
          <span className={styles.navLabel}>New production</span>
        </NavLink>

        <div className={styles.navGroup}>
          {nav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) => `${styles.navItem} ${isActive ? styles.navItemActive : ""}`}
            >
              <span className={styles.navIcon}>{item.icon}</span>
              <span className={styles.navLabel}>{item.label}</span>
              {item.count ? <span className={styles.navCount}>{item.count}</span> : null}
            </NavLink>
          ))}
        </div>

        {recent.length > 0 && (
          <div className={styles.recent}>
            <div className={styles.groupLabel}>Working on</div>
            <ul className={styles.recentList}>
              {recent.map((p) => {
                const running = active.some((r) => r.video_id === p.video_id);
                return (
                  <li key={p.video_id}>
                    <NavLink
                      to={`/projects/${p.video_id}`}
                      className={({ isActive }) => `${styles.recentItem} ${isActive ? styles.recentItemActive : ""}`}
                      title={p.selected_title || p.video_id}
                    >
                      <span className={styles.recentThumb}>
                        {p.preview_image ? (
                          <img src={fileUrl(p.video_id, p.preview_image)} alt="" loading="lazy" />
                        ) : (
                          <FilmIcon width={14} height={14} />
                        )}
                        {running && <span className={styles.recentLive} aria-label="running" />}
                      </span>
                      <span className={styles.recentName}>{p.selected_title || p.video_id}</span>
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        <div className={styles.spacer} />

        <div className={styles.tools}>
          <NavLink
            to="/system/image-lab"
            title={collapsed ? "Image lab" : undefined}
            className={({ isActive }) => `${styles.navItem} ${styles.navItemTool} ${isActive ? styles.navItemActive : ""}`}
          >
            <span className={styles.navIcon}><SparkIcon /></span>
            <span className={styles.navLabel}>Image lab</span>
          </NavLink>
        </div>

        <details className={styles.systemPanel} aria-label="System status">
          <summary className={styles.systemSummary}>
            <span className={styles.systemDots} aria-hidden="true">
              {lights.map((l) => (
                <span key={l.key} className={`${styles.systemDot} ${styles[`tone_${l.tone}`]}`} />
              ))}
            </span>
            <span className={styles.navLabel}>Studio availability</span>
            {active.length > 0 && <span className={styles.activePill}>{active.length} running</span>}
          </summary>
          <ul className={styles.systemList}>
            {lights.map((l) => (
              <li key={l.key} className={styles.systemRow} title={l.detail}>
                <span className={`${styles.systemIcon} ${styles[`tone_${l.tone}`]}`}>{l.icon}</span>
                <span className={styles.systemName}>{l.name}</span>
                <span className={styles.systemValue}>{l.value}</span>
              </li>
            ))}
          </ul>
          {(chain || readiness.data?.llm || spend) && (
            <div className={styles.providers}>
              {chain && <ProviderChain label="Research" links={chain} />}
              {readiness.data?.llm && <ProviderChain label="Writing" links={readiness.data.llm.chain} />}
              {spend && (
                <p className={styles.spend} title="Estimated at list prices; free and self-hosted providers cost nothing.">
                  Paid AI today ~${spend.today_estimated_usd.toFixed(2)} of ${spend.daily_limit_usd.toFixed(2)} limit
                </p>
              )}
            </div>
          )}
        </details>

        <div className={styles.account}>
          <span className={styles.avatar} aria-hidden="true">
            {(identity.data?.username ?? "·").slice(0, 1).toUpperCase()}
          </span>
          <span className={styles.accountWho} title={identity.data?.reviewer ?? ""}>
            {identity.data?.username ?? "…"}
          </span>
          <button
            type="button"
            className={styles.signOut}
            onClick={() => signOut.mutate()}
            disabled={signOut.isPending}
          >
            {signOut.isPending ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </nav>

      <main className={styles.main}>
        <div className={styles.content} key={location.pathname}>{children}</div>
      </main>
    </div>
  );
}

function ProviderChain({ label, links }: { label: string; links: ProviderLink[] }) {
  return (
    <div className={styles.chain}>
      <span className={styles.chainLabel}>{label}</span>
      <span className={styles.chainLinks}>
        {links.map((l) => (
          <span
            key={l.name}
            className={`${styles.chainLink} ${l.ready ? styles.chainReady : ""}`}
            title={l.detail ?? (l.paid ? "Paid - used only after the free options" : "Free")}
          >
            {l.name}{l.paid ? " $" : ""}
          </span>
        ))}
      </span>
    </div>
  );
}

function BrandMark({ collapsed = false }: { collapsed?: boolean }) {
  return (
    <NavLink to="/" className={styles.brand} title="Content Machine">
      <span className={styles.brandMark} aria-hidden="true">
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="10.5" fill="none" stroke="currentColor" strokeWidth="1.2" opacity="0.5" />
          <circle cx="12" cy="12" r="5" fill="currentColor" />
        </svg>
      </span>
      {!collapsed && (
        <span className={styles.brandName}>
          Content <em>Machine</em>
        </span>
      )}
    </NavLink>
  );
}
