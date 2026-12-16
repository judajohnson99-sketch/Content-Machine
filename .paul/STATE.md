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

Done, Phase 1 (backend): `metadata["compute"] = "cloud-only"` (or
CM_COMPUTE_MODE) means a project never queues GPU work; a depicted scene
nothing local can serve ends WAITING_FOR_ASSET_PICK (exit 2), not FAILED.

Done, Phase 2 (first slice): from-goal accepts `compute`; project summaries
report it; the goal composer has a "Phone mode" toggle that defaults on for
narrow screens; scene discovery drops the generate/cloud options and refuses a
generation request in phone mode; PWA manifest and iOS/Android meta tags added.
Tests: Python 1106 (1 skip), webapp 168, frontend 107, tsc clean.

Done, upload: POST /api/v1/library/upload/ (multipart `file`) catalogs a photo
or clip from the phone with the sender recorded and NO rights or description,
so it cannot be used until the owner annotates it. Cap CM_MAX_UPLOAD_MB
(default 1024), types png/jpg/webp/gif/mp4/mov/m4v/webm (no HEIC). The library
has an "Upload from this device" button. Tests: Python 1109 (1 skip), webapp
175, frontend 109, tsc clean.

Done, awaiting-pick banner: scene summaries carry `awaiting_pick` (flag set and
no picture yet); the scene picker lists those scenes and jumps to one. Phase 2
is complete apart from the gaps below. Tests: Python 1112 (1 skip), webapp 175,
frontend 111, tsc clean.

Done, Phase 3a (render spec): a scene may carry `trim_start_seconds` (footage
in-point; refused on a still) and `text` ({content, position top|center|bottom,
start_seconds, end_seconds}). Text goes through a file with expansion off, needs
ffmpeg drawtext plus a font (CM_FONT_FILE or a common system font) and is
refused up front when either is missing; a scene with text always renders
piecewise. storyboard_raw_scenes carries both fields to the spec. Also fixed:
the render.py CLI now calls render() like the pipeline, so footage and long
plans no longer fail from the CLI. Tests: Python 1119 (1 skip), webapp 175,
frontend 111.

Done, Phase 3b (editor): POST /api/v1/projects/{id}/edit/ applies one change
(reorder, set_duration, set_trim, set_text) via project.edit_storyboard: all or
nothing, checked against the renderer's rules (crossfade/length, footage only
for trim, text needs drawtext and a font), audited in metadata["edits"] with the
session user, marks render PENDING, never touches provenance. Scene summaries
now carry media_kind, trim_start_seconds and text. The workspace has an "Edit
the film" panel (up/down reorder, seconds, clip start, text, then "Render the
edited film"). Tests: Python 1122 (1 skip), webapp 180, frontend 118, tsc clean.

Not done: low-resolution preview render (an edit needs a full Produce to see);
remove-scene and add-scene edits; drag reordering; the Kdenlive export ignores
trim and text; PWA icons are placeholders; no service worker; no guided prompt
after an upload; audio upload unsupported; nothing has been tried on a real
phone or in a browser. Next: a preview render at low resolution, then remove
scene (must also unpin owner media for it).
