---
description: "content-machine — current position and resume point"
type: ProjectState
about: "content-machine"
---

# Project State

The single resume file.

## Current Position

Two lines of work are combined here: `main` (visual asset discovery and its
validation) and `creator-platform-redesign` (the owner's five-phase plan).

Milestone: ship one real video end to end (the owner's five-phase plan;
Phase 1 is the gate). The HP desktop is still off; nothing this pass generated
media on hardware or spent money.

Done (Phase 1 item 1): found why Produce sat in QUEUED and shipped the video.
Cause: the Celery worker had been running since 8 Oct and the 10 Oct dependency
upgrade replaced Django 6.0 under it, so the first lazily imported query
compiler raised `ImportError: cannot import name 'RemovedInDjango2028Warning'`.
The task died on its first line - before it could mark the row RUNNING - so the
row stayed QUEUED with no celery_task_id and the UI showed a job that merely
looked slow. Two duplicate workers were also answering as the same default node
name. Fixed by restarting one named worker, then by making the worker a
supervised `./dashboard` service (`worker` window, node `cm-dash@<host>`,
liveness by `celery inspect ping` since it holds no port, a foreign worker
reported and never killed). Re-ran Produce through the real service path: the
worker claimed it, reused the 15 GPU scene images already on disk from 8 Oct,
synthesised narration with Piper, rendered 1920x1080 / 30fps / 90.000s,
QC 15/15 PASS.

Done (validation on `main`, in the content-machine-cloud environment): a real
`melt` 7.22 + frei0r export of a mixed production (library still, stock photo,
stock footage) verified, rendered through MLT, QC PASS, licence trail present in
the handoff and archive; the previously failing Kdenlive tests pass there.
Required credits are appended to the package description and fail closed.
Pixabay validated live: PIXABAY_API_KEY is an environment variable on that
environment (the key travels in the URL, so a network secret cannot carry it),
pixabay.com is allowed, and one image search returned HTTP 200 with 3
candidates, status PENDING_OWNER_APPROVAL. The YouTube Data API key was also
validated live there, as a proxy-injected secret for www.googleapis.com
(YOUTUBE_API_KEY=proxy makes YouTubeProvider omit the key= param). Its setup
script is `apt-get update` then `apt-get install -y melt frei0r-plugins`.

Done (merge of `main`): perceptual quality assessment and Unified Visual Asset
Discovery are now on this branch. One per-scene workflow
(`scripts/visual_assets.py`) ranks the owner library, stock photography/footage
(Pexels, Pixabay, Unsplash via official APIs, `scripts/stock_providers.py`) and
a planned ComfyUI generation together (`scripts/asset_ranking.py`) under an
approval policy (`scripts/asset_licensing.py`, only `supervised` enabled).
Choosing becomes an ordinary owner-media pin, so render, Review Center, package
and the Kdenlive archive carry source, licence, creator, retrieval date and
approval. Stock stays unapproved until a person approves first use; a GPU that
is off defers a generation rather than failing a search. In the redesigned
workspace these land as a "Scene by scene" section on the Assets step and a
perceptual-quality section on the Production step; `ReviewPanel` already shows
the quality report at Review. The superseded Card-based `Media`/`Produce`
blocks from `main` were dropped - `parseStep` maps those legacy step ids onto
the new ones.

Verified: ffprobe and a full `ffmpeg -f null` decode of the MP4; QC report PASS
with no failures; canonical suite; webapp pipeline/engine/dashboard-settings;
a fresh research task consumed by the supervised worker (run 63 SUCCEEDED).

Blockers (need the owner): the project is NEEDS_ATTENTION on exactly two gate
blockers - `provenance.images.production_grade` is unset (only a person may set
it) and the mix measures -20.3 LUFS against a -16.0 target for narration. Still
open from before: no free web search provider; the PC is off. No
Pexels or Unsplash key exists (Pexels has paused new key issuance), and
api.pexels.com and api.unsplash.com are not allowed in the cloud environment,
so neither has been searched live. The GTX 1060 PC is not connected and no
worker is enrolled, so 768x432 is unverified on hardware (procedure in
WORKER_RUNBOOK.md, not run). The Kdenlive editor itself has not opened the
project. WORKER_VISION stays disabled.

Tooling: project skills (shared, web, `cm-*`) are vendored in `.claude/skills/`;
see its REGISTRY.md.

Next: Phase 1 items 2-4 (one duration source of truth and natural titles,
research findings applied by default with a reason shown where they are not,
one status state machine). The duration conflict - the project is a
90-second excerpt, the concept says 6 minutes, and research suggested a third
length - is the owner's call and gates item 3's default. Then add real stock API keys
and run one search per provider, and when the GPU PC is on choose a generated
candidate for one scene and follow WORKER_RUNBOOK.md "Vision on the GPU worker".
When Pexels reopens key issuance, allow api.pexels.com and add the key
(Authorization header, no Bearer prefix); Unsplash is optional. With the PC on,
run "Validating 768x432" in WORKER_RUNBOOK.md and record peak VRAM and seconds,
then vision calibration, updating the PC agent, a working search provider and
repairing job output ownership.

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

Latest request: build one baseline from `main` and `creator-platform-redesign`
as new commits, without publishing the redesign's original commits. Those
commits, both stashes and every existing branch are kept as they were.

Before that, on `creator-platform-redesign`: the owner's five-phase plan (ship one real video; stock assets
with a licence ledger; narration via Claude API + local TTS; a JSON timeline
renderer; an editing-knowledge skill), worked in gated phases with proof and a
commit per phase. Phase 1 item 1 is done and verified; items 2-4 are not
started. Piper narration already works locally, which narrows Phase 3 to the
script side plus a Kokoro comparison. The unified visual-asset milestone that
arrived with `main` was built without GPU or provider credentials; its graphs
were never refreshed.

Before that, on `main`: post-merge validation. Installed melt and frei0r plugins
in the cloud container (not repo changes), ran the real Kdenlive export, wrote
the Windows GPU validation procedure and refreshed the code graph. Provider and
GPU validation are blocked on network access, keys and the desktop being on.
