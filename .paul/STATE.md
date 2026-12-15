---
description: "content-machine — current position and resume point"
type: ProjectState
about: "content-machine"
---

# Project State

The single resume file.

## Current Position

Milestone: post-merge integration validation of PR #4 (unified visual asset
discovery), on main. One per-scene workflow (`scripts/visual_assets.py`) ranks
the owner library, stock (Pexels, Pixabay; Unsplash optional and off) and a
planned ComfyUI generation under the `supervised` approval policy; graduated
autonomy is defined and disabled. Required credits are appended to the package
description and fail closed.

Validated here: a real `melt` 7.22 + frei0r export of a mixed production
(library still, stock photo, stock footage) verified, rendered through MLT,
QC PASS, licence trail present in the handoff and archive; the previously
failing Kdenlive tests pass. Code graph refreshed (`graphify update .`).

YouTube Data API key validated live (saved as a proxy-injected secret for www.googleapis.com; set YOUTUBE_API_KEY=proxy so YouTubeProvider omits the key= param).
Pixabay validated live: PIXABAY_API_KEY is an environment variable on the
content-machine-cloud environment (the key travels in the URL, so a network
secret cannot carry it), pixabay.com is allowed, and one image search returned
HTTP 200 with 3 candidates, status PENDING_OWNER_APPROVAL. That environment's
setup script is `apt-get update` then `apt-get install -y melt frei0r-plugins`;
the full suite passes there (1102 tests, 1 skip).

NOT validated: no Pexels or Unsplash key exists (Pexels has paused new key
issuance) and api.pexels.com and api.unsplash.com are not allowed, so no search
ran against them; the GTX 1060 PC is not connected and
no worker is enrolled, so 768x432 is unverified on hardware (procedure written
in WORKER_RUNBOOK.md, not run). The Kdenlive editor itself has not opened the
project. WORKER_VISION stays unset.

Tooling: project skills (shared, web, `cm-*`) are vendored in `.claude/skills/`; see its REGISTRY.md.

Next: when Pexels reopens key issuance, allow api.pexels.com and add the key
(Authorization header, no Bearer prefix), then one search; Unsplash is optional; when the PC is on, run the "Validating 768x432"
section of WORKER_RUNBOOK.md and record peak VRAM and seconds; then vision
calibration and the creator-workflow next steps (update the PC agent, a working
search provider, repair job output ownership).

## Standing decisions

| Decision | Impact |
|---|---|
| Build outward from the existing Create pipeline, never replace it | Every plan extends rather than rewrites |
| First milestone is the full loop, not Publish alone | Phases must reach Learn, not stop at upload |
| Always-on VPS target; the local PC is optional better compute | Every stage tolerates the PC being off |
| Defer a persistent datastore | JSON-on-disk until architecture forces the change |
| `scripts/*.py` is the one domain layer | webapp/frontend are control surfaces, never a second authority on pipeline state |

Safety boundaries (production_grade, fail-closed gate, audio rights, paid
provider last and off, stdlib render path, graph is a lens) live in CLAUDE.md
and are not restated here.

## Deferred

| Issue | Revisit |
|---|---|
| Persistent datastore for research/publishing/performance history | When JSON-on-disk demonstrably strains |
| Multi-platform publishing beyond YouTube | After the YouTube loop is proven |
| Publishing cadence target | After the first full cycle produces real data |
| Monetization | After the loop runs unattended and consistently |

## Session Continuity

Latest request: "mobile mode" so research, asset discovery and editing work from
a phone or tablet with the GPU PC off. Decision with the owner: no-GPU imagery
is stock + owner library + procedural abstract plates only; no hosted image API.
GPU and worker code is untouched; the VPS does all the work, the phone is a
control surface.

Done (Phase 1, backend): a project opts in with `metadata["compute"] =
"cloud-only"` (or CM_COMPUTE_MODE=cloud-only for a deployment). Such a project
never queues GPU work and never auto-requires depicted imagery. A depicted scene
nothing local can serve ends as WAITING_FOR_ASSET_PICK (exit 2, NEEDS_ATTENTION),
not FAILED. Default behaviour is unchanged; full suite passes (1104, 1 skip).

Render finding for the editor: scene specs support duration, motion, transitions
and image or video clips, but no in-point/out-point trim and no text overlays.

Not done: nothing exposes the cloud-only setting in the web UI yet, and the
WAITING_FOR_ASSET_PICK status is not yet surfaced in the frontend. Next: Phase 2
(phone-first PWA routes: new project with cloud-only on, per-scene asset picker,
camera-roll upload), then add trim and text overlays to the render spec.
