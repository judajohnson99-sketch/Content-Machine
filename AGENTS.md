# Content Machine — architecture for coding agents

Concise map for agents working in this repo. `CLAUDE.md` carries the rules and
the working method; `.paul/STATE.md` is the resume point; `README.md` is the
user manual (read by section, not whole).

## Layers

```
CLI (./content-machine)           thin wrapper; fixes the working directory
  └── scripts/project.py          lifecycle orchestration + the publication gate
        ├── scripts/generation.py provider routing for images
        ├── scripts/audio.py      layered audio composition + rights checks
        ├── scripts/render.py     spec + assets -> MP4 (ffmpeg)
        ├── scripts/qc.py         probes a finished MP4 for faults
        └── scripts/make_visuals.py procedural plates + provenance forensics
scripts/visual_assets.py          per-scene sourcing: library + stock + generation
      ├── scripts/stock_providers.py  Pexels/Pixabay/Unsplash adapters (official APIs)
      ├── scripts/asset_ranking.py    one explainable ranking for all candidates
      └── scripts/asset_licensing.py  stock rights records + the approval policy
scripts/experiment.py             content hypotheses, ranking, scaffolding
scripts/knowledge.py              Obsidian vault + derived Graphify graph
scripts/worker.py                 remote GPU worker control plane (queue,
      ├── scripts/worker_api.py   leases, state machine) + its HTTP surface
      └── scripts/worker_agent.py the agent that runs ON the GPU machine
generate.py                       standalone article generator (pre-existing)
```

`project.py` imports the subsystems rather than reimplementing their rules,
so each rule exists in exactly one place. Keep it that way.

## Directories

| Path | What |
|---|---|
| `scripts/` | all pipeline code |
| `tests/` | unittest suites, one per subsystem |
| `projects/<video-id>/` | one video: spec, metadata, assets, output, logs |
| `experiments/` | concepts.json + reusable VideoSpec templates |
| `config/` | example spec and the ComfyUI workflow template |
| `jobs/` | generation job state, worker registry, worker queue (runtime, gitignored) |
| `knowledge/` | Obsidian vault: the canonical human-readable knowledge layer |
| `knowledge/graphify-out/` | knowledge graph derived from the vault (gitignored) |
| `graphify-out/` | code graph derived from this repo's source (gitignored) |

## The two contracts

- **`video_spec.json`** is the renderer's contract and stays minimal.
- **`metadata.json`** holds everything editorial: concept, titles, status,
  provenance, plans, review checklist.

Content structure can evolve without touching the renderer. Do not push
editorial fields into the spec.

## Generation architecture

```
caller ──► GenerationRequest ──► Router ──► Provider ──► assets + persisted job
                                   │
       comfyui ─► procedural ─► gemini ─► api   (order: GENERATION_ORDER)
```

- Providers implement `configured()`, `health()`, `generate()` and declare
  `produces_depicted` / `costs_money`. Vendor specifics never leak out.
- `require_depicted` on a request excludes abstract-only providers.
- Jobs are keyed by a hash of the request — that is the idempotency key.
  Writes are atomic; interrupted jobs resume with history intact.
- Failed providers get a persisted cooldown. Unconfigured ones do not.
- Metered providers (`gemini`, `api`) sit after every free one and are inert
  until deliberately configured. `gemini` needs `GEMINI_IMAGE_ENABLED` on top
  of a key, because `GEMINI_API_KEY` already exists for the creative brief and
  must not silently start buying images too.

Adding a provider: subclass `Provider`, add it to `build_providers()`, add it
to `DEFAULT_ORDER` if it should be routed by default, and add tests using the
`FakeProvider` harness in `tests/test_generation.py`.

## Visual asset sourcing

`scripts/visual_assets.py` turns a storyboard scene into ranked *candidates*
(`library`, `stock`, `generated`, `cloud`) and, when a person chooses one,
into the thing the pipeline already understands: a catalog asset pinned to
the scene via `ownermedia` (`owner_media.visuals[].scene_id`, with `lineage`).
There is no second asset path; render, Review Center and Kdenlive read the
same selection. Rules to keep:

- Discovery reads and ranks; it never downloads, generates or spends.
- A stock candidate's `rights.commercial_use` is false until
  `asset_licensing.approve()`; `ownermedia.verification_problems` blocks
  external media that lacks a genuine approval record.
- Rights are read from the candidate stored at search time, never from a
  request body.
- Choosing a generation delegates to the `scenes` stage (router + GPU
  worker queue); a GPU that is off is a deferral, never a failure.
- Uncalibrated vision/CLIP similarity is advisory in ranking and never
  raises confidence. Nothing here sets `production_grade`.
- Graduated autonomy is a disabled row in `AUTONOMY_LEVELS`; reuse of an
  approved asset (both levels) requires `approval_covers` for the new use.
- Required credits are appended to the package description automatically and
  `visual_assets.attribution_problems` blocks the gate when they cannot be met.
- Unsplash stays off unless `UNSPLASH_ENABLED` is set (production access and
  usage terms unverified).

Per-project state: `projects/<id>/visual_assets.json` (last search per scene
and the decision). Per-asset history: `usage` in the catalog.

## Remote GPU worker

The router is synchronous, and the workstation being off is the normal state.
So the remote GPU is **not** a provider: it is a queue the VPS owns.

```
VPS (control plane, always on)          PC (worker, replaceable)
scripts/worker.py      queue + rules    scripts/worker_agent.py
scripts/worker_api.py  HTTP      <----  outbound HTTPS only
jobs/queue/<job_id>.json                ComfyUI on 127.0.0.1:8188
jobs/workers/<id>.json
```

- **Outbound only.** The worker dials the VPS; nothing dials the worker.
  There is no inbound path into the home network and ComfyUI is never
  exposed or proxied - only the agent on that machine talks to it.
- **The job id is the request digest**, the same idempotency key the router
  uses. On success the control plane writes an ordinary completed-job record
  into `jobs/`, so the next `visuals` run *reuses* the remote result. Nothing
  above `generation.py` knows a worker exists.
- **A queued job waits.** With no capable `ONLINE` worker nothing touches it:
  it spends no attempt, trips no cooldown and never fails. `wait_reason`
  reports `WAITING_FOR_CAPABLE_WORKER`.
- **Worker liveness is derived** from heartbeat age (`ONLINE`/`STALE`/
  `OFFLINE`), never stored. A worker that loses power cannot leave a stale
  `ONLINE` claim behind it.
- **An attempt is spent at claim time**, so `max_attempts` bounds real work
  rather than waiting. Lease expiry counts as a spent attempt; abandonment
  therefore cannot loop forever.
- **A fresh `lease_id` per claim** is what makes expiry safe: once a job is
  reaped and handed on, the previous holder's late write is refused (409)
  instead of overwriting work in progress.
- **Transitions are table-driven and fail-closed** (`worker.TRANSITIONS`),
  and each one is appended to the job's `transitions` log with actor and
  detail. A worker may only report `SUBMITTED`/`RUNNING`/`UPLOADING` - it
  cannot declare its own job succeeded.
- **Manifests are re-verified from disk** on the receiving side. A listed
  file that was never uploaded, an uploaded file missing from the manifest,
  or a hash that does not match the staged bytes are all refusals.
- **`reap()` runs at the top of every API request**, so recovery needs no
  background timer: whatever happens next performs it.
- Rendering reuses `generation.ComfyUIProvider` via its `progress=` callback,
  which is both how `SUBMITTED`/`RUNNING` are reported and how the agent
  renews its lease mid-render. There is one implementation of the ComfyUI
  protocol.

Secrets: `worker enroll` prints a token once and stores only its SHA-256.
Identity is resolved *from* the token, so a request never asserts who it is.

## Pipeline stages

```
IDEA ─► RESEARCH ─► BRIEF ─► CONTENT ─► VISUAL/AUDIO PLAN ─► ASSET GENERATION
  ─► ASSEMBLY ─► QC ─► PACKAGING ─► READY_FOR_REVIEW ─► [human] ─► PUBLISH
```

Implemented today: RESEARCH (format profiles in `scripts/research.py`, and
source-backed subject research in `scripts/subject_research.py` for concepts
flagged `requires_subject_research`) → BRIEF/CONTENT (`scripts/creative.py`,
including batched per-scene visual motifs) → VISUAL/AUDIO PLAN → ASSET
GENERATION (`scripts/storyboard.py` + `scripts/generation.py`) → ASSEMBLY →
QC → PERCEPTUAL QUALITY (`scripts/quality.py`, informs review; only objective
defects gate it; optional local vision model via `scripts/vision.py`, judged on
the GPU worker under the `scripts/gpu_coordination.py` lease, calibrated with
`scripts/vision_calibration.py`) → PACKAGING → READY_FOR_REVIEW. Publishing and analytics are not built;
see README "Not built yet".

Subject research is search-backed only - it never asks an LLM what it
"knows" about a topic - and fails closed rather than caching thin or
unsourced results. It is cached once per video
(`research/subjects/<video-id>.json`) and reused by `creative` and
`storyboard`; concepts that don't set `requires_subject_research` never pay
for it. `storyboard`'s per-scene visual motifs are likewise generated in one
batched LLM call per video (`creative.generate_scene_motifs`), not one call
per scene, and cached into `storyboard.json`'s `scene_motifs`.

## Knowledge layer

`knowledge/` is an Obsidian vault and the **source of truth** for durable
knowledge. `knowledge/graphify-out/` holds the graph derived from it. Flow is
one-way: notes → graph. Nothing may depend on the graph that is not
recoverable from the notes.

Do not confuse the two graphs. `graphify-out/` at the repo root is the **code**
graph (how the pipeline works). `knowledge/graphify-out/` is the **knowledge**
graph (how topics, research, decisions and constraints relate).

### Using it

Before substantive work, retrieve a ranked brief instead of reading the corpus:

```bash
./content-machine knowledge context "add a second narration voice"
```

It prints, under a hard token budget, the active position from
`.paul/STATE.md`, recent `projects/<id>/metadata.json` status, ranked
one-line note summaries with paths, and `file:line` pointers from the code
graph. It reads; it never writes. Flags: `--full N`, `--budget N`, `--notes N`,
`--code N`. The `context` skill wraps it.

To follow a specific relationship instead:

```bash
./content-machine knowledge query "what blocks the kids_sleep niche?"
graphify path "A" "B" --graph knowledge/graphify-out/graph.json
graphify explain "Concept" --graph knowledge/graphify-out/graph.json
```

`./content-machine knowledge status` reports `STALE` when notes changed since
the graph was built; `graph.json` nodes carry `type`, `confidence`,
`captured_at`, `contributor` and `source_url` from note frontmatter.

### Capturing into it

When work produces something durable — a verified research finding, a decision
and its reasoning, an insight validated against measured data, a newly measured
constraint, a recurring entity or topic — persist it:

```bash
./content-machine knowledge capture --type finding --title "..." \
  --summary "..." --evidence "<file, run, URL or measurement>" \
  --confidence VERIFIED --link "Adult Sleep" <<'EOF'
body markdown
EOF
```

Importable as `knowledge.capture()`. The gate is fail-closed: an unrecognised
type, missing evidence or a thin body is refused.

Capture, then refresh. Do not run two refreshes at once — the second is refused
by a lock, because a race between them ends with the older corpus winning.

**Do not capture operational activity.** Render logs, QC verdicts, job status,
asset counts and per-project editorial fields belong in
`projects/<id>/metadata.json` and `experiments/concepts.json`, which stay
authoritative. A note points at those files; it does not restate them.

## Autonomy boundaries

Safe to do unattended: generate assets, render, QC, package, reach
`READY_FOR_REVIEW`, run the test suite, queue and run remote GPU work.

Requires a human: setting `production_grade`, enabling either metered image
provider (`gemini`, `api`), publishing anything publicly, and any spending.

`READY_FOR_REVIEW` is the hard stop. Nothing downstream of it is automated,
and no code path may set a production-grade claim on a person's behalf.

## External orchestration

`scripts/contract.py` publishes a versioned integration contract -
`./content-machine contract [--json|--static]` and
`GET /api/v1/system/contract/` - describing the operations an outside
orchestrator (NeuroSpace, governed by MAGI) may delegate, each with its cost
class and whether it ends at a human gate, plus the boundaries that are
enforced in code and where each audit trail lives. It is derived from the
existing read models and decides nothing; the running system wins over the
document. Content Machine requires no orchestrator. `docs/NEUROSPACE_CONTRACT.md`
covers the versioning policy and what is deliberately out of scope.

## Testing

```bash
./content-machine test          # full suite
python3 -m unittest tests.test_generation   # routing/providers/jobs only
python3 -m unittest tests.test_knowledge    # capture gate + corpus accounting
python3 -m unittest tests.test_worker       # queue, leases, API, agent
```

Tests inspect real media with ffprobe and exercise the real CLIs. External
services are never contacted: the ComfyUI and Gemini adapters run against
local stand-in HTTP servers, and router logic uses `FakeProvider`. No test
requires a GPU, the workstation, or a paid API.

Tests that redirect module state (`generation.JOBS_DIR`,
`project.PROJECTS_DIR`) must restore it in `tearDown`.

## Security

Secrets come from the environment (`.env`, gitignored). Never commit,
hard-code, or log a key. `COMFYUI_URL` has no default — do not add one, on
either machine. Do not expose ComfyUI publicly; it has no authentication.
The worker control plane binds `127.0.0.1` by default and its bearer token
travels in a header, so anything reachable from outside needs TLS in front.

## Deployment boundary

The VPS (4 cores, 3.8 GB RAM, no GPU) is the always-on orchestration and
reliability layer — it renders, QCs, packages, and serves procedural plates.
It is not a diffusion host; do not attempt to install one there. Heavy
generation belongs on the workstation's ComfyUI or an external API.

The VPS is also the control plane and the source of truth for remote GPU
work. The GPU machine holds no queue and no state worth backing up, which is
what makes it replaceable: losing it costs throughput, not data.

## Web control center

`webapp/` (Django + DRF) and `frontend/` (React + TS + Vite) are a visual
control center over this pipeline, not a second implementation of it.
`scripts/*.py` is the one shared domain layer — the CLI, DRF views, and
(from Phase 2 on) Celery tasks all call the same typed functions
(`list_projects`, `status_report`, `run_*`, `record_review_decision`, …);
`argparse.Namespace` stays confined to the CLI's own argparse-to-typed shim
and never crosses into `webapp/`. `apps/engine` is the only Django app that
imports `scripts.*`; everything else imports `apps.engine.services`.
`project_lock` (an `fcntl.flock` per `projects/<id>/.lock`) is the one
concurrency primitive, called from inside the shared domain functions so the
CLI and the web layer get identical protection. See
`/root/.claude/plans/effervescent-snuggling-lighthouse.md` for the full
architecture (shared-domain boundary, Celery/`worker.py` ownership split,
Postgres data-ownership table, concurrency, and the human-review domain
operation design).
