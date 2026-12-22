# Content Machine

A local, deterministic pipeline that turns still images + audio into a
YouTube-ready video package, with a **human approval gate before any
publishing**. Everything below is implemented and tested; see
[Not built yet](#not-built-yet) for the honest boundary.

## Architecture

```
                    ┌─ ComfyUI (workstation, preferred)
generation router ──┼─ procedural (always-on, abstract only)
        │           └─ external API (off unless configured)
        │
worker queue ───────── remote GPU, when the workstation is off right now
        │              (the PC dials in; the job waits until it does)
        ▼
project assets ─► validate ─► render ─► thumbnails ─► QC ─► package ─► READY_FOR_REVIEW ─► [human] ─► publish
                                                                                            (not built)
```

| Component | File | Responsibility |
|---|---|---|
| Generation router | `scripts/generation.py` | provider-agnostic image generation: ComfyUI → procedural → API |
| Creative brief | `scripts/creative.py` | one LLM call for title/script/description/image direction per video, plus batched per-scene visual motifs |
| Format research | `scripts/research.py` | per-niche statistical shape (duration, pacing, visual categories) |
| Subject research | `scripts/subject_research.py` | search-backed, source-attributed facts for a video's subject, cached once; fails closed rather than falling back to model knowledge |
| Storyboard | `scripts/storyboard.py` | deterministic per-scene plan (narration slice, prompt, motion, transition) from a video's script and visual/audio plan |
| Motion | `scripts/motion.py` | pure ffmpeg filter-string arithmetic for Ken Burns motion and scene transitions |
| Renderer | `scripts/render.py` | images + audio + spec → H.264/AAC MP4 (FFmpeg) |
| Quality control | `scripts/qc.py` | probes a finished MP4 for spec conformance and render faults |
| Project lifecycle | `scripts/project.py` | `init` / `validate` / `research` / `creative` / `storyboard` / `scenes` / `run` orchestration |
| Entry point | `./content-machine` | thin wrapper; fixes the working directory |
| Fixtures | `scripts/make_test_fixtures.py` | generates test images/audio via FFmpeg |
| Article generator | `generate.py` | pre-existing; writes Markdown articles via an LLM |
| Knowledge layer | `scripts/knowledge.py` | the Obsidian vault and its derived Graphify graph |
| Worker control plane | `scripts/worker.py` | the remote-GPU queue: leases, retries, manifests, audit trail |
| Worker API | `scripts/worker_api.py` | the HTTP surface the worker dials into |
| Worker agent | `scripts/worker_agent.py` | runs **on** the GPU machine; outbound only |

Design notes:

- **`video_spec.json` is the renderer's contract and stays minimal.**
  Editorial fields (concept, audience, titles, scenes, status) live in
  `metadata.json`, so content structure can evolve without touching the
  renderer.
- `project.py` imports `render.py` and `qc.py` rather than reimplementing
  their validation, so each rule exists in exactly one place.
- Ingested assets are **hardlinked**, not copied — a project costs
  essentially no extra disk.

## Installation

```bash
sudo apt-get install -y ffmpeg     # provides ffmpeg + ffprobe
```

No Python packages are required for rendering — the pipeline uses only the
standard library plus the system FFmpeg binaries. (`requirements.txt` covers
the separate `generate.py` article generator.)

## Configuration

`generate.py` reads `.env` (see `.env.example`). The render pipeline needs
no credentials. `.env` is gitignored; never commit API keys.

## Project format

```
projects/<video-id>/
├── video_spec.json   render contract (consumed by render.py)
├── metadata.json     editorial spec + pipeline status
├── images/           still images (hardlinked from source)
├── audio/            audio track
├── thumbnail/        candidate_1..3.jpg, extracted from the render
├── output/           <video-id>.mp4, qc_report.json, publication_package.json
└── logs/             run_<timestamp>.log
```

### `video_spec.json`

| Field | Required | Description |
|---|---|---|
| `width`, `height` | yes | Output resolution. Must be even (H.264 requirement). |
| `fps` | yes | Frame rate. |
| `duration_seconds` | yes | Exact output length. |
| `images.source_dir` | yes | Directory of `.png`/`.jpg`/`.jpeg`, relative to the project. |
| `images.seconds_per_image` | no (`4.0`) | Time per image. |
| `audio.file` | yes | Audio track, relative to the project. |
| `ken_burns.enabled` | no (`true`) | Slow pan/zoom on each still. |
| `ken_burns.zoom_start` / `zoom_end` | no (`1.0` / `1.15`) | Zoom range. |
| `crossfade.enabled` | no (`true`) | Crossfade between images. |
| `crossfade.duration_seconds` | no (`0.75`) | Must be less than `seconds_per_image`. |
| `output_path` | no | Only used when calling `render.py` directly. |

Images cycle automatically when there are fewer than the duration needs;
audio loops when shorter than the video. Output is deterministic — the same
inputs produce a byte-identical MP4.

## Commands

### Create a project

```bash
./content-machine init my-video \
  --images /path/to/images \
  --audio  /path/to/track.mp3 \
  --title  "My Video Title" \
  --concept "what this video is" \
  --audience "who it's for"
```

Optional: `--width` `--height` `--fps` `--duration` `--seconds-per-image`
`--copy` (copy instead of hardlink) `--force` (re-init).
**Duration defaults to the audio track's length.**

### Generate visuals

```bash
./content-machine providers              # which providers are reachable now
./content-machine visuals my-video       # generate images through the router
```

Images come from whichever provider is healthy, in order: the workstation's
ComfyUI, then procedural plates, then an external API. See
[Generation](#generation). The prompt comes from `metadata.visual_plan.prompt`
unless `--prompt` overrides it.

### Research, brief, and a multi-scene storyboard

```bash
./content-machine research my-video      # source-backed subject facts (only if the concept requires them)
./content-machine creative my-video      # title, script, description, image direction
./content-machine storyboard my-video --scenes 8   # a scene-by-scene plan
./content-machine scenes my-video        # one image per scene, via the same provider router
```

`research` is a no-op for concepts that don't set `requires_subject_research`
- most niches never pay for it. When a concept does set it (e.g. narrated
factual content), `creative` and `storyboard` both refuse to run until a
cached artifact exists at `research/subjects/<video-id>.json`: the narration
script and the storyboard's per-scene visual motifs may only draw on those
sourced facts, never on an LLM's own unverified memory of the topic. Scene
motifs are generated in one batched LLM call per video, not one per scene,
and cached into `storyboard.json`'s `scene_motifs` so rebuilding the
storyboard doesn't call the model again.

### One-click produce

```bash
./content-machine produce my-video --concept-id sleep-brown-noise-dark --duration 1800
./content-machine produce my-video --scenes      # force storyboard -> one image per scene
./content-machine produce my-video --no-scenes   # force the single plate set
```

`produce` runs the whole chain - research (a no-op unless the concept
requires it) → creative → images → audio → assemble/render → QC → package -
calling the same stage functions the individual commands do, so every
stage's caching and reuse applies. Which image path it takes is decided by
`produce_uses_scenes()`: a project with narration, or one that already has a
storyboard, gets storyboard → scenes (motion, transitions, one image per
scene); everything else - the long static and slow-drift ambient formats -
keeps the single plate set that those formats' render costs were measured
against. `--scenes`/`--no-scenes` override that rule.

### Queue a render for the GPU machine

```bash
./content-machine worker enroll home-gpu-01 --capabilities comfyui,sd15
./content-machine worker serve                 # on the VPS
./content-machine worker agent                 # on the GPU machine
./content-machine worker enqueue my-video
./content-machine worker jobs
```

Full protocol, lifecycle and safety rules: [Remote GPU worker](#remote-gpu-worker).

### Validate

```bash
./content-machine validate my-video
```

Checks structure, spec validity, supported formats, and that every asset
actually decodes (not merely that it exists).

### Render everything

```bash
./content-machine run my-video
```

Runs validate → render → thumbnails → QC → perceptual quality → package.

Exit codes: `0` READY_FOR_REVIEW · `2` NEEDS_ATTENTION (e.g. QC failed or
metadata incomplete) · `1` hard failure.

Outputs `projects/my-video/output/`:
- `<video-id>.mp4` — the video
- `qc_report.json` — every check with pass/fail and detail
- `quality_report.json` — the perceptual quality assessment (see
  [Perceptual quality](#perceptual-quality))
- `publication_package.json` — MP4 + sha256, thumbnail, title, description,
  tags, QC result, generation details, and a `publish` block that stays
  `approved_by_human: false` until a human acts

A project only reaches `READY_FOR_REVIEW` when QC passes **and** a title and
description are set. QC passing is not sufficient.

### Check a project's state

```bash
./content-machine status my-video
```

Reports what the project's verdict is **now**, recomputed from what is on
disk, rather than echoing what `metadata.json` recorded earlier:

```
project:  exp-c-narrated-sleep
recorded: READY_FOR_REVIEW
verdict:  NEEDS_ATTENTION
blocking:
  - visuals are not production-grade: ...
WARNING:  recorded status 'READY_FOR_REVIEW' is STALE - a re-run would produce 'NEEDS_ATTENTION'
digest:   CHANGED - project inputs differ from those the recorded verdict was computed from
```

`run` stores a `gate_digest` over every gate-relevant input (spec, asset
hashes, provenance, title/description, the linked concept, audio clearance).
`status` recomputes it, so editing a project after a run surfaces as
staleness instead of leaving a verdict that no longer holds. Same exit codes
as `run`, and it renders nothing.

### Render without a project

```bash
python3 scripts/render.py --spec config/video_spec.example.json
python3 scripts/qc.py --video output/video/test_render.mp4 --spec config/video_spec.example.json
```

## Testing

```bash
./content-machine test          # 420 tests, ~2 min
```

Covers the real CLIs end to end and inspects real media with ffprobe:
codecs, resolution, FPS, duration, faststart atom order, audio looping
audibility, byte-level determinism, image cycling, every validation error
path, hardlink deduplication, the READY_FOR_REVIEW gate, and idempotent
re-runs.

Generation is covered too: provider selection and failover, retry, cooldown,
malformed provider responses, job reuse and restart recovery, and the
production-grade claim lifecycle. The ComfyUI adapter runs against a local
stand-in HTTP server, so no test needs a GPU, the workstation, or a paid API.

The [remote worker](#remote-gpu-worker) is covered over real sockets: token
authentication and revocation, derived liveness, capability matching, claim
and lease semantics, a zombie worker's stale lease being refused, lease
expiry returning work to the queue, retry exhaustion, permanent failure,
every illegal transition, upload digest/size/filename/extension refusals,
manifest re-verification, the handoff into the generation job store, and a
full agent cycle end to end. Also the invariant that matters most: a job
queued while the PC is off waits at attempt 0 and never fails.

Regenerate fixtures with `python3 scripts/make_test_fixtures.py`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `ffmpeg executable not found` | `apt-get install ffmpeg` |
| `'width' must be an even number` | H.264 needs even dimensions. |
| `crossfade.duration_seconds must be less than seconds_per_image` | Shorten the crossfade or lengthen each image. |
| `unreadable/corrupt image(s)` | ffprobe reports zero dimensions — the file is damaged despite a valid extension. |
| `NEEDS_ATTENTION` with QC PASS | Title/description missing in `metadata.json`. |
| Render fails | The last 40 lines of ffmpeg stderr are logged, and copied into `projects/<id>/logs/`. |
| Worker job stuck at `WAITING_FOR_CAPABLE_WORKER` | Nothing is wrong: no `ONLINE` worker has the required capabilities. `worker workers` shows why. The job waits at attempt 0. |
| `cannot listen on 127.0.0.1:8788` | Something else has the port. Set `WORKER_API_PORT` or pass `--port`. |
| Agent: `CONTROL_PLANE_URL is not set` | None of the three worker variables has a default. See [Setup](#setup). |
| Agent: `control plane refused ... (HTTP 401)` | Wrong or revoked token. Re-issue with `worker enroll <id> --rotate` (this invalidates the current one). |
| Agent: `(HTTP 409) stale or wrong lease` | The lease expired and the job was returned to the queue mid-render. Raise `WORKER_LEASE_SECONDS` if renders legitimately take longer. |
| Job `FAILED` after one attempt | A permanent fault the worker reported — usually a missing checkpoint or a bad workflow template. `worker show <job-id>` has the detail. |

## Audio

`scripts/audio.py` builds a complete track from layered sources. Every layer
comes from a named **provider**, and every layer carries a licence
determination — audio whose rights cannot be established is refused, not
silently used.

```bash
python3 scripts/audio.py providers            # what can produce audio
python3 scripts/audio.py voices               # narration voices + licence evidence
python3 scripts/audio.py compose --plan plan.json --output track.wav --manifest m.json
./content-machine audio <video-id>            # build a project's track from its plan
```

| Provider | Needs | Rights |
|---|---|---|
| `noise` | ffmpeg only | generated-original |
| `tone` | ffmpeg only | generated-original |
| `rain` | ffmpeg only | generated-original (procedural, not a field recording) |
| `silence` | ffmpeg only | generated-original |
| `file` | a local asset | **must declare** source/license/commercial_use |
| `tts` | piper-tts + voice model | per-voice, verified from its MODEL_CARD |

An audio plan lives in `metadata.json` under `audio_plan.composition` and
defaults its length to the video's `duration_seconds`:

```json
{
  "normalize": true, "target_lufs": -20,
  "fade_in_seconds": 4, "fade_out_seconds": 4,
  "layers": [
    {"id": "bed", "provider": "rain", "params": {"intensity": "steady"}, "gain_db": -14},
    {"id": "vo",  "provider": "tts",  "params": {"text": "..."}, "start_seconds": 2}
  ]
}
```

Composition fits each layer to the exact target (generated sources are
synthesised at length, so they have no loop seam; file sources loop with
optional `crossfade_loop_seconds` at the join), applies gain/fades/offsets,
mixes, optionally loudness-normalises, then verifies duration and rejects a
silent result. Output is 48 kHz stereo PCM, matching what the renderer
encodes.

**Determinism:** noise sources are seeded (`DEFAULT_NOISE_SEED`) and Piper
runs with zeroed noise scales, so the same plan yields byte-identical audio.

### Narration

Piper runs locally, offline and free, at ~0.33× realtime on this host.

```bash
.venv/bin/pip install piper-tts
mkdir -p ~/.local/share/piper-voices && cd ~/.local/share/piper-voices
BASE=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/libritts_r/medium
curl -sSLfO $BASE/en_US-libritts_r-medium.onnx
curl -sSLfO $BASE/en_US-libritts_r-medium.onnx.json
```

**Voice licensing is verified, not assumed.** `en_US-libritts_r-medium` is
CC BY 4.0 (commercial use permitted, attribution required — the manifest
surfaces the required attribution string, and it flows into the publication
package). Two commonly-suggested voices are explicitly blocked in code:
`lessac` (Blizzard 2013, research-only) and `hfc_female` (CC BY-**NC**-SA).

### Rights gate

`run` refuses READY_FOR_REVIEW when `audio_manifest.json` reports
`commercial_use_cleared: false`, naming the offending layers.

## Generation

Images are requested through one provider-agnostic interface
(`scripts/generation.py`). Callers describe *what* they want; the router
decides *where* it happens.

| Provider | Needs | Produces | Cost |
|---|---|---|---|
| `comfyui` | `COMFYUI_URL` reachable | depicted imagery | free (your GPU) |
| `procedural` | ffmpeg only | abstract plates only | free |
| `gemini` | `GEMINI_IMAGE_ENABLED` + a key | depicted imagery | **metered** |
| `api` | `IMAGE_API_URL` + `IMAGE_API_KEY` | depicted imagery | **metered** |

### Routing

```
comfyui healthy?  ──yes──►  use it
      │ no
procedural healthy? ──yes──►  use it   (skipped if depicted imagery is required)
      │ no
gemini configured? ──yes──►  use it   (never reached unless you opt in)
      │ no
api configured?   ──yes──►  use it   (never reached unless you set both vars)
      │ no
    fail, with every attempt recorded on the job
```

Order is `GENERATION_ORDER` (default `comfyui,procedural,gemini,api`). Both
metered providers come after every free one deliberately: a transient local
failure must not silently start spending money. Each is inert until
deliberately configured, and each health check is configuration-only — pinging
a metered endpoint can itself cost money.

**Enabling `gemini` is a separate act from having a Gemini key.**
`GEMINI_API_KEY` already exists for the creative brief, so a key alone does
not switch on paid image generation; `GEMINI_IMAGE_ENABLED=1` does, and it
means "I am consenting to spend". Without it the provider is skipped exactly
like an absent one. It talks to the REST API over stdlib HTTP — no SDK is
added to the generation path — and records `cost_usd: null` rather than
inventing a dollar figure the API never reported.

**The workstation being off is a normal state, not an error.** `COMFYUI_URL`
has no default; unset means "no workstation", so a VPS run never probes
itself. When ComfyUI is unreachable the pipeline keeps working on procedural
plates.

A provider that fails is put in a cooldown (`GENERATION_COOLDOWN`, default
300s) that survives a restart, so a dead provider is not re-hammered on every
job. Being *unconfigured* is not a failure and earns no cooldown — there is
nothing to recover from.

### Depicted imagery

`procedural` cannot produce a depicted scene and never claims it can. When a
project's concept sets `procedural_visuals_acceptable: false`, the router
excludes abstract-only providers instead of generating assets the publication
gate is guaranteed to reject — with the PC off and no API configured, that
request fails loudly rather than quietly producing the wrong thing.

### Jobs

Every generation is a persisted job under `jobs/` (gitignored), keyed by a
hash of the request. That key is the idempotency guarantee: re-running an
identical request reuses the finished job instead of regenerating — and
possibly re-paying for — the same assets. Reuse is conditional on the assets
still being on disk. A job interrupted mid-flight resumes with its attempt
history intact, and writes are atomic, so a crash cannot leave an unreadable
job file.

```bash
python3 scripts/generation.py providers
python3 scripts/generation.py generate --prompt "..." --out DIR --count 2
python3 scripts/generation.py jobs
```

### ComfyUI setup

Set `COMFYUI_URL` to your workstation (e.g. `http://192.168.1.50:8188`).
Nothing is hard-coded and no endpoint is assumed.

The submitted graph is a template, with `%prompt%`, `%negative%`,
`%width%`, `%height%`, `%latent_width%`, `%latent_height%`, `%seed%` and
`%model%` substituted in. Prompt text is JSON-escaped, so quotes and newlines
cannot corrupt the graph. Point `COMFYUI_WORKFLOW` at your own export to use
a different pipeline without touching code.

The default template is `config/comfyui_workflow_lowvram_upscale.json`: it
renders a latent no larger than `COMFYUI_LATENT_MAX_PIXELS` (default 262144,
i.e. 512x512 - what the GTX 1060 3GB worker is verified to fit) with the
request's aspect ratio, then upscales to the requested `%width%x%height%`
inside the graph (core `ImageScale` node, no extra models). The pipeline's
1080p request is honoured without asking the card for a 1080p latent, and the
request digest still describes the asset that was asked for.
`config/comfyui_workflow.example.json` is the direct-latent variant for a card
with the VRAM. No checkpoint name is hard-coded: `%model%` is the request's
model, else `COMFYUI_MODEL`, else the first checkpoint ComfyUI reports
installed; a configured name ComfyUI does not have is refused before any GPU
time is spent, and a CUDA out-of-memory is treated as permanent (a smaller
latent budget is the fix, not a retry).

Do not expose ComfyUI to the public internet. Keep it on the LAN or behind a
VPN/SSH tunnel; it has no authentication of its own.

## Remote GPU worker

The VPS is always on and has no GPU. The workstation has a GPU and is off
most of the time, behind a home router. A remote worker reconciles those two
facts: **the VPS holds the queue and the truth, and the PC is a replaceable
worker that dials out to ask for work.**

```
VPS (control plane, always on)             PC (worker, GTX 1060 3GB)
  jobs/queue/<job_id>.json                   ./content-machine worker agent
  jobs/workers/home-gpu-01.json   <--------- outbound HTTPS only
  ./content-machine worker serve             ComfyUI on 127.0.0.1:8188
```

Nothing ever connects *to* the PC. There is no inbound path into the home
network, no port forwarded, and ComfyUI is never exposed or proxied — the
only thing that talks to it is the agent on that same machine, over
loopback. Losing the PC costs throughput, not data.

### Why a queue and not a provider

The generation router is synchronous, and the PC being off is the normal
state, not an error. Routing to a provider that cannot answer for six hours
would burn retry attempts and put a cooldown on a machine that is merely
asleep. A queued job instead simply **waits**: it consumes no attempt, trips
no cooldown, never fails, and says so — `WAITING_FOR_CAPABLE_WORKER`.

The connection back to the pipeline is the job id. A job id *is* a
`GenerationRequest` digest, which is already the router's idempotency key
(see [Jobs](#jobs)), so when a remote render finishes the control plane writes
an ordinary completed-job record and the next `visuals` run **reuses** it
instead of regenerating. Nothing above `generation.py` knows a worker exists.

### Setup

On the VPS, enroll the worker. The token is printed once; only its SHA-256 is
stored, so a leaked registry file does not leak the credential.

```bash
./content-machine worker enroll home-gpu-01 --capabilities comfyui,sd15
./content-machine worker serve                    # binds 127.0.0.1:8788
```

On the GPU machine, check out this repository too — the agent renders through
`generation.ComfyUIProvider`, which reads the workflow template from
`config/comfyui_workflow.example.json` under its own checkout unless
`COMFYUI_WORKFLOW` points elsewhere. A checkout without that file fails the
job permanently rather than retrying. Then set three things — none of them
has a default — and run the agent:

```bash
CONTROL_PLANE_URL=https://vps.example      # where the VPS answers
WORKER_TOKEN=<the token printed above>     # keep it in .env, gitignored
COMFYUI_URL=http://127.0.0.1:8188          # that machine's own ComfyUI

./content-machine worker agent
```

`COMFYUI_URL` is not defaulted to loopback even here, where loopback is the
right answer: "unset" has to keep meaning "no ComfyUI on this host" on every
machine, or the VPS inherits a default that makes it claim to be a
workstation.

**The control plane binds loopback and speaks plain HTTP.** The bearer token
travels in a header, so put TLS in front of it — a reverse proxy, or reach it
through an SSH or WireGuard tunnel. Binding anything else has to be asked for
explicitly (`WORKER_API_BIND`), because it cannot be the safe default.

`WORKER_RUNBOOK.md` is the short operational version of this section: the
exact start order for both machines, the SSH tunnel, and what the common
failures look like.

### Queueing work

```bash
./content-machine worker enqueue <video-id>            # from the visual plan
./content-machine worker enqueue --prompt "..." --out DIR
./content-machine worker jobs
./content-machine worker workers
./content-machine worker show <job-id>                 # full audit trail
./content-machine worker cancel <job-id>
./content-machine worker reap                          # expire leases by hand
```

Queueing is idempotent on the request digest: the same request queued twice
is one job, and a request that has *already* been generated is refused rather
than re-rendered.

`visuals` and `scenes` queue here **automatically** when a concept requires
depicted imagery, every synchronous provider has declined, and a worker with
the `comfyui` capability is enrolled (online or not). The stage then exits
with code 2 - `NEEDS_ATTENTION` in the web layer, never `FAILED` - and
`metadata.status.visuals`/`.scenes` reads `WAITING_FOR_GPU_WORKER`. Nothing
retries and nothing spends: the job waits on the queue at attempt 0 until
the PC claims it. Once the render lands, re-running the stage (or Produce)
finds the completed job through the digest and continues without
regenerating anything. Per-scene jobs record their `job_id` on the storyboard
scene so the lineage is visible before the image exists. With no worker
enrolled the failure stays a failure, exactly as before.

Readiness for depicted imagery is derived on every read from the registry's
last heartbeat (`worker.depicted_readiness()`), never stored:
`no_worker`, `worker_offline`, `worker_stale`, `comfyui_unavailable`,
`model_unavailable` (the checkpoint it would use is not installed),
`worker_busy`, `worker_ready`. The agent reports ComfyUI reachability, the
GPU and its VRAM, the installed checkpoints and the checkpoint it will use
in each heartbeat, which is what makes those states honest. The concept
catalogue and the web control center read the same function.

### Job lifecycle

```
QUEUED ─► CLAIMED ─► SUBMITTED ─► RUNNING ─► UPLOADING ─► SUCCEEDED
   ▲          │           │           │           │
   │          └───────────┴───────────┴───────────┴──► RETRY_WAIT ─┐
   └──────────────────────────────────────────────────────────────┘
                                                      └──► FAILED
   any non-terminal state ───────────────────────────────► CANCELLED
```

The table of permitted moves is the only way a job changes state; anything
else is refused with a 409 and recorded. Every move appends to the job's
`transitions` log with who did it, when, which attempt, and why — so a bad
outcome is reconstructible afterwards rather than inferred.

| Rule | Why |
|---|---|
| An attempt is spent at **claim** time | `max_attempts` then bounds real work, not waiting. A job nobody can run spends nothing, however long it sits. |
| Each claim mints a fresh `lease_id` | Once a job is reaped and handed on, the previous holder's late upload is refused instead of overwriting work in progress. |
| Lease expiry counts as a spent attempt | A PC that claims and dies repeatedly is bounded, not an infinite loop. |
| A heartbeat does **not** renew a lease | Liveness is not progress. An agent that is breathing while its render has hung still loses the job. |
| `RETRY_WAIT` backs off exponentially | 60s, then 120s, capped at 15 min. |
| A worker can report a **permanent** failure | A missing checkpoint will still be missing in five minutes; burning two more GPU attempts on it only delays you finding out. |
| A worker may only report `SUBMITTED`/`RUNNING`/`UPLOADING` | It cannot declare its own job succeeded. Only the control plane does that, and only after verifying the manifest. |

`reap` runs at the top of every API request, so recovery needs no background
timer: whatever the worker does next performs it.

### Worker state

`ONLINE` / `STALE` / `OFFLINE` is **derived from heartbeat age** every time it
is read, never stored — a worker that loses power cannot leave an `ONLINE`
flag behind it. Default thresholds: `ONLINE` within 90s, `STALE` to 10 min,
`OFFLINE` beyond. A revoked worker is `OFFLINE` however recently it spoke.

Only an `ONLINE` worker whose capabilities cover the job's
`required_capabilities` is offered it, so a CPU-only worker is never handed a
ComfyUI render.

### Assets and manifests

Assets are uploaded one at a time as raw bytes with their SHA-256 declared in
a header, staged per job, and published only once a manifest accounts for
them. The manifest is built from the bytes on the worker and **re-verified
from the staged bytes on the VPS** — two independent hashes of the same file,
so a truncated upload is a refusal rather than a corrupt asset that fails
later in QC. A listed file that was never uploaded, an uploaded file missing
from the manifest, a filename that is not a plain safe image name, or a hash
that does not match are all refused.

Published assets are named exactly as a local ComfyUI render would be
(`gen_<digest>_NN.png`), so a remote result is indistinguishable downstream.

### What a worker still cannot do

A remote render is recorded as `produces_depicted: true` — ComfyUI does
produce depicted imagery, and that is the strongest claim any machine may
make. It does **not** set `production_grade`: that stays a human act (see
[The production-grade claim](#the-production-grade-claim)), so review is still
blocked until you make it. The publication gate also re-inspects the
artefacts themselves, so a worker that uploads a flat placeholder is caught
there regardless of what it reported.

## Visuals

`scripts/make_visuals.py` produces the deterministic procedural plates the
`procedural` provider serves — gradients, vignetting, dither — tuned to stay
above the QC blackdetect luminance floor:

```bash
python3 scripts/make_visuals.py --style deep-night --out projects/<id>/images --count 1
```

These are genuinely generated abstracts, **not photographs**, and must never
be described as such. Whether they are a real deliverable depends on the
concept:

- A dark plate for a brown-noise sleep video **is** the intended asset.
- A plate standing in for "rain on a window at night" **is not** — that
  concept needs depicted imagery.

Projects record this in `provenance.images.production_grade`, and the gate
is **fail-closed**: the claim must be explicitly `true`. An absent claim
blocks review, because "nobody decided" is not "no objection".

The gate does not rely on that claim alone. `make_visuals.py` stamps PNG
`tEXt` provenance into every plate it generates, and flat fills are measured
directly, so when a project's concept declares
`procedural_visuals_acceptable: false` the **images themselves** are
inspected. Editing `provenance.images` cannot relabel a placeholder as a
production asset.

This is what makes failover safe: falling back to `procedural` degrades
quality but cannot slip a placeholder past review as a production asset.

### The production-grade claim

`visuals` records the provider it used, and never claims an asset is
production-grade. It can only establish the negative — an abstract-only
provider means `production_grade: false`. Certifying the positive stays a
human act, which is what keeps `READY_FOR_REVIEW` a real boundary.

The claim describes *specific assets*. Generating different ones clears it,
so a human approval cannot be inherited by images it was never made about.
Re-running an identical request reuses the job, and the existing claim stands.

### Review checklist

`metadata.review_checklist` travels into the publication package.
READY_FOR_REVIEW means *assembled and ready to be checked*, not cleared to
publish — so items like "fact-check the narration" belong here rather than
as blockers.

### Perceptual quality

QC answers whether a render is technically valid. `scripts/quality.py`
answers whether a valid render has problems a viewer or listener would
notice, judged against the production's own intent — darkness, stillness and
a steady bed are defects in an explainer and the point of a sleep video. It
runs on every `run`, and can be re-run without re-rendering:

```bash
./content-machine quality my-video
```

| Evaluation | What it measures |
|---|---|
| Scene imagery vs creative intent | each distinct scene image's lighting key, brightness and vividness against the viewing profile, and its colour against the direction's palette |
| Scene imagery: depiction, composition, artifacts *(optional)* | a local vision model (Ollama) scores each *depicted* image for prompt adherence, composition and visible artifacts, and compares scene styles for consistency; off by default, never a paid call - see "Vision model" below |
| Scene-to-scene continuity | lightness and colour change between consecutive scenes, with tolerance that widens with dissolve length; scenes unlike the rest of the video |
| Rendered frames | flash frames and frame-to-frame steps where the edit planned no cut, in the delivered MP4 |
| Delivered soundtrack | the MP4's own audio re-measured against the composed track's criteria (only new problems are reported) |
| Soundtrack dynamics | startle spikes, dropouts and loudness drift across the whole programme |
| Soundtrack repetition | an audible loop, from the spectral shape's autocorrelation |

Thresholds come from an intent profile (sleep / calm / narrative, from the
listening context and the concept) and the visual direction's palette and
lighting. Every finding says where it is (timestamp, scene ids) and every
evaluation says how it was measured.

Three rules: an evaluation that could not run is **Not evaluated** with its
reason, never a pass; taste-dependent findings inform review and never block
it — only objective defects in the delivered video (clipping, silence) join
the gate, as does a report that no longer describes the video on disk; and an
OK verdict means nothing measurable is wrong, not that the video is good.
The report is shown in the Workspace (with a Re-assess action) and in the
Review Center, ahead of the human grades.

#### Vision model (prepared, not yet run on real hardware)

`scripts/vision.py` is a provider seam like `generation.py`: a `VisionProvider`
(Ollama today) behind a `Runner` that tries an ordered model chain
(`QUALITY_VISION_MODELS`, default `qwen3-vl:2b` then `moondream`), validates
every answer against a strict schema (integer 1-5 scores, artifacts from a
closed vocabulary), caches judgements by image hash + model + rubric + intent,
and honours a per-job time budget. Only *depicted* images are judged: abstract
plates are "not applicable", never scored. Each dimension reports one of
evaluated / partly evaluated / **Not evaluated**, with the reason (no model
configured, model not installed, GPU busy, timeout, unparseable answer ...).

- **Where it runs.** The VPS has no GPU, so the GPU worker judges each image
  right after rendering it, while it already holds the GPU
  (`WORKER_VISION=1`), and ships the judgements with the completed job as
  *advisory evidence* bound to the image hashes. The control plane
  re-validates them; `quality.py` reads evidence, then the cache, then a
  direct provider. A worker still cannot declare success or set
  `production_grade`.
- **GPU coordination.** Renders win. Vision takes a file lease
  (`jobs/_gpu.lock`, `GPU_LOCK_PATH`) the render also holds, defers
  (`gpu_busy`) when ComfyUI has queued work, frees ComfyUI's models before
  loading its own, and unloads (`keep_alive: 0`) when the batch ends: one
  hold and one model load per batch, not per image.
  `QUALITY_VISION_GPU_COORDINATION=auto|on|off`.
- **Findings are advisory and honest about calibration.** A finding never
  blocks. Until a model is measured against `calibration/vision`, thresholds
  come from `config/vision_thresholds.json` `default`, composition and
  consistency findings are capped at *info*, and every finding says "not yet
  calibrated". No model ships calibrated.
- **Calibration.** `calibration/vision` holds a labelled dataset built from
  the repo's own procedural plates with labels known by construction
  (prompt/image matches and mismatches, injected blur/noise/duplicated
  objects/text, off-centre compositions, same-style sets with one odd image).
  It exercises the harness; it is not a human-reviewed ground truth and a
  passing score on it does not prove a model judges real renders well. Add
  real renders with `vision_calibration.py label-template` / `import-real`.
  `vision_calibration.py run --model M [--apply]` measures per dimension and,
  with `--apply`, records only the dimensions that met their criteria.
- **GPU worker setup.** `scripts/vision_setup.py doctor | env --write | pull |
  smoke | service`; the minimum steps are in WORKER_RUNBOOK.md.
- **Tests** mock the model (`tests/test_vision.py`,
  `test_vision_calibration.py`, `test_vision_setup.py`,
  `test_gpu_coordination.py`); nothing here has been run against a real model.

## Experiments

Content hypotheses live in `experiments/concepts.json`; reusable VideoSpec
templates live in `experiments/templates/`. Each concept carries its
audience, format, visual/audio concept, monetization hypothesis, risks, and
explicit **continue** and **kill** evidence — a hypothesis without a kill
condition is not an experiment.

```bash
python3 scripts/experiment.py list              # ranked by expected information value
python3 scripts/experiment.py show <concept-id> # full detail
python3 scripts/experiment.py blockers          # what stands between us and production
python3 scripts/experiment.py validate          # check the batch is well-formed
python3 scripts/experiment.py scaffold <concept-id> <video-id> [--images DIR --audio FILE]
```

`scaffold` turns a concept into a real project directory, copying the
hypothesis and kill criteria into `metadata.json` so a result is always
attributable to the experiment that produced it. With assets it is
immediately renderable; without them it is created with
`status.assets: PENDING`.

**Ranking is computed, not hand-assigned** (`experiment.score()`):

```
benefit  = uncertainty_reduction x generalizability x repeatability x monetization_clarity
cost     = production_complexity + generation_dependence
discount = 1 - (policy_risk - 1) x 0.15
EIV      = benefit / cost x discount
```

This deliberately ranks *information value*, not appeal: a concept expected
to fail still scores well if failing would be cheap and instructive.

### Measured production constraints

Recorded in `concepts.json` under `production_constraints`, measured on this
host (4 cores, no GPU) rather than estimated:

- **Render throughput, 1080p:** 3.33x realtime (24fps, no Ken Burns), 2.84x
  (30fps, no Ken Burns), 2.14x (30fps, Ken Burns). A 3-hour video costs
  ~55–85 min of CPU, capping output at roughly 2–3 long videos/day.
- **Dark-visual luminance floor:** perceived luma below ~26/255 trips the QC
  `blackdetect` check and blocks READY_FOR_REVIEW. Dark sleep visuals must
  sit at or above roughly `#1a1a2e`.
- **Audio loop seam:** the renderer loops audio but does **not** crossfade
  the join. Long-form ambient needs either a seam-free source or a renderer
  enhancement before it is publishable.

### The binding constraint is audio, not images

`experiment.py blockers` groups concepts by what they actually need. Only
**5 of 20** are producible with today's toolchain — and every blocked one is
blocked on *audio* (TTS, music licensing, or multi-track mixing), not on
image generation. ComfyUI unblocks imagery; it does not unblock most of this
batch.

## Knowledge

Two layers, one direction of flow:

```
knowledge/                  canonical, human-readable, committed   (SOURCE)
  └── graphify-out/         graph.json + graph.html + GRAPH_REPORT.md   (DERIVED)
```

`knowledge/` is an **Obsidian vault** and the source of truth for durable
knowledge: doctrine, content niches, verified research, measured constraints,
and what past runs taught us. Open the folder as a vault and start at
`Knowledge Graph.md`.

**Graphify is a lens, not a database.** It reads the vault and derives how
those notes relate. The graph is rebuilt from scratch on every refresh and is
safe to delete. Operational state stays where it already lives —
`experiments/concepts.json` and `projects/<id>/metadata.json` — and a note
points at those files rather than restating them.

### Commands

```bash
./content-machine knowledge status              # notes, graph size, staleness
./content-machine knowledge refresh             # rebuild the graph from the vault
./content-machine knowledge open                # open the interactive graph
./content-machine knowledge query "what blocks the kids_sleep niche?"
```

`refresh` runs Graphify's extraction and clustering over `knowledge/` with the
`claude-cli` backend — it drives the local Claude Code session, so it needs no
extra Python package and spends nothing through a metered API. Override with
`--backend` (or `GRAPHIFY_BACKEND`) only deliberately. `--force` re-extracts
every note instead of using the incremental cache.

`status` reports `STALE` as soon as any note is newer than the graph, so a
refresh is never guessed at.

Refreshes are serialised by a lock in the output directory: two of them race on
the same files, and the loser silently overwrites the winner with a graph built
from an older corpus. A second refresh is refused rather than allowed to
clobber. Each refresh also re-names communities from scratch — reused labels go
stale the moment the corpus changes shape, and all three artefacts should come
out of one pass agreeing with each other.

### The three artefacts

Every refresh writes all three into `knowledge/graphify-out/`:

| Artefact | For | How to open |
|---|---|---|
| `graph.html` | humans | click the link in `Knowledge Graph.md`, or `knowledge open` |
| `GRAPH_REPORT.md` | humans | opens as a note inside Obsidian |
| `graph.json` | agents and tooling | `knowledge query`, or `graphify --graph` |

Obsidian will not render a local HTML file inside a note — an `<iframe>` at a
vault file is blocked — so the entry-point note uses a relative link, which
Obsidian hands to the system browser. That is the mechanism that actually
works; there is no embed to invent.

### Capturing knowledge

Agents persist what they learn instead of letting it die in a transcript:

```bash
./content-machine knowledge capture \
  --type finding \
  --title "Made-for-Kids RPM" \
  --summary "Realised RPM under MFK treatment is X." \
  --evidence "https://support.google.com/youtube/answer/..." \
  --confidence VERIFIED \
  --link "Kids Sleep" --link "Open Research Questions" <<'EOF'
The body, in markdown, read from stdin.
EOF
```

Notes land in `knowledge/Captured/` with frontmatter in Graphify's own ingest
convention (`type`, `confidence`, `captured_at`, `contributor`, `source_url`),
so the next refresh carries that provenance straight onto the graph node. The
same gate is available in Python as `knowledge.capture()`.

**The gate is fail-closed and narrow.** A capture is refused unless it declares
one of six types — `decision`, `finding`, `insight`, `constraint`, `entity`,
`topic` — cites its evidence, and carries enough substance to be worth
re-reading. Operational activity is deliberately not capturable: render logs,
QC verdicts, job status and asset counts belong in `metadata.json`.

### Two graphs

| Graph | Corpus | Location | Refresh |
|---|---|---|---|
| Code graph | this repo's source | `graphify-out/` | `graphify update .` |
| Knowledge graph | the vault | `knowledge/graphify-out/` | `./content-machine knowledge refresh` |

Both are gitignored and regenerable. If a graph and its source disagree, the
source wins — re-run rather than trusting the graph.

## Web control center

`webapp/` (Django + DRF, its own `.venv`) and `frontend/` (React + TS +
Vite) are a visual control center over this CLI, not a second pipeline.
`scripts/*.py` stays the one shared domain layer — `apps/engine` is the only
Django app that imports it, via typed functions (`list_projects`,
`status_report`, every `run_*` stage function, `project_lock`), never a
duplicated implementation. `argparse.Namespace` stays confined to the CLI's
own argparse shim; Django/Celery only ever see typed calls.

Currently: read-only project listing/status, plus stage triggers
(`research`/`creative`/`storyboard`/`scenes`/`audio`/`visuals`/`run`/`produce`)
that run the same `run_*` function the CLI does, off the request thread via
Celery + Redis. `apps/pipeline.PipelineRun` is the one new Postgres table —
coordination state only (status/exit_code/`client_request_id` dedup), never
a second authority over `metadata.json`/`gate_blockers()`. Every mutating
call is serialized per project by `project_lock`, shared with the CLI; a
concurrent request on a busy project gets `409` fail-fast rather than
hanging behind an in-progress run. Celery never touches
`scripts/worker.py`'s remote-GPU job state machine — it only calls
`generation.Router.generate()`/`worker.enqueue_project(...)` exactly as the
CLI does, and job progress after that handoff stays `worker.py`'s alone,
polled separately.

```bash
cd webapp && .venv/bin/python manage.py runserver 127.0.0.1:8010   # API
cd webapp && .venv/bin/celery -A cmweb worker --loglevel=info       # background stages
redis-server                                                        # Celery broker (or docker-compose.dev.yml)
cd frontend && npm run dev                                          # UI, :5173
```

The Workspace and Review Center show the deliverable itself - the render
(seekable, via HTTP range requests), thumbnail candidates, the QC report,
the publication package's blocking list, generated images with their scene
lineage, the composed audio with each layer's licence, the storyboard plan
and run logs - through two read-only endpoints:

- `GET /api/v1/projects/{id}/assets/` — `scripts.project.project_assets()`
  verbatim: what exists on disk plus each artefact's own summary. It computes
  no verdict; `status_report()` remains the only thing that does.
- `GET /api/v1/projects/{id}/files/{path}` — one file, only from
  `output/`, `thumbnail/`, `images/`, `audio/` or `logs/`, resolved by
  `scripts.project.project_file_path()` - the single rule for which files
  may leave a project directory (no traversal, no root files such as
  `metadata.json`, no symlinks resolving outside the project). Every refusal
  is a 404. Session-authenticated like everything else.

`POST .../produce/` accepts an optional `scenes` boolean matching the CLI's
`--scenes`/`--no-scenes`; omit it for the automatic rule.

A production can be started from scratch in the browser ("New production"):

- `GET /api/v1/concepts/` — `scripts.experiment.concept_catalog()`: every
  concept, ranked as `experiment.py list` ranks them, with a per-concept
  *readiness* derived from configuration alone (procedural plates
  acceptable or a depicted-image provider configured; audio requirement
  synthesisable; `SEARCH_PROVIDER` set when subject research is required).
  It is honest about what would stop a run here, and never a quality claim.
- `POST /api/v1/projects/` `{video_id, concept_id, duration?}` — the same
  scaffold `experiment.py scaffold` performs (`scaffold_project()`), 201 with
  the new project's summary, 409 if the id is taken, 400 for an unknown
  concept or a malformed id. Starting production is then the ordinary,
  idempotent `POST .../produce/`, so "couldn't create" and "couldn't start"
  stay distinct failures. The Workspace shows the running/last job with its
  message and log tail, and refreshes the deliverable when the job ends.

`./content-machine providers` now also reports the search provider, since
subject research fails closed without one.

Readiness and the GPU queue are visible through
`GET /api/v1/system/readiness/` (`experiment.host_capabilities()`, which now
carries `depicted_imagery` and `remote_gpu`), `GET /api/v1/system/gpu-jobs/`
and `GET /api/v1/projects/{id}/gpu-jobs/` (`worker.jobs_for_project()`),
and `GET /api/v1/pipeline-runs/` (in-flight and recently finished runs
across projects, for the dashboard). The human production-grade claim has a
web surface: `POST /api/v1/projects/{id}/visual-grade/`
`{production_grade: bool, notes}` calls `project.record_visual_grade()`
with the session user as reviewer (CLI: `./content-machine visual-grade
<id> true|false --reviewer <who>`); the Review Center asks for an explicit
inspection confirmation before it will send `true`, and a machine still only
ever writes `false`. `project_assets()` now attaches each image's lineage
(job, provider, worker, model, prompt, seed, size) from the generation job
store, plus `images_provenance` and `visual_plan`.

The concept catalogue carries a `kind` per concept: `reference` (the curated
showcase set - dreamlike, depicted-only, synthesisable audio, 60 s quality
preview; a channel preference recorded in `experiments/concepts.json`, not a
pipeline rule), `experiment` (the ranked batch) and `technical` (dark-screen
regression concepts). New Production leads with the reference catalogue and
keeps technical concepts out of the default view.

Full architecture (shared-domain boundary, Celery/`worker.py` ownership
split, Postgres data-ownership table, concurrency, human-review domain
operation): `/root/.claude/plans/effervescent-snuggling-lighthouse.md`.

### Dashboard from a phone (`./dashboard`)

One command runs the control centre for use from a phone over an SSH
tunnel: Django on `127.0.0.1:8000`, Vite on `127.0.0.1:5173` and the Celery
job worker, each in its own window of a tmux session named `dash`, so all
three survive an SSH disconnect. Nothing binds `0.0.0.0`; the tunnel is the
only way in.

```bash
./dashboard start      # idempotent; prints the phone instructions
./dashboard status     # running/stopped, pid, port, health check per service
./dashboard logs       # last 40 lines of each; logs api|ui|worker [-n N] [-f]
./dashboard restart    # stop, then start
./dashboard stop       # stops all three and closes the "dash" session only
```

The job worker is a supervised service, not something to remember to start.
Every action the UI offers (Produce, Research, Render) is a `PipelineRun` row
plus a Celery task; with no worker consuming the queue those rows sit in
`QUEUED` indefinitely and the page shows a job that merely looks slow. It
holds no port, so `status` identifies it by its Celery node name
(`cm-dash@<host>`) and health-checks it with `celery inspect ping` - a
`SILENT` answer means the process is alive but not serving. A worker this
script did not start is reported as `FOREIGN` and left alone, never killed.

`restart` is the required step after a dependency upgrade: a long-lived
worker holds its imports in memory, so upgrading Django underneath one makes
the next task fail with an `ImportError` instead of running - the row stays
`QUEUED`, because the task dies before it can mark itself `RUNNING`.

From Termux on the phone (`pkg install openssh` once):

```bash
ssh -N -L 5173:127.0.0.1:5173 -L 8000:127.0.0.1:8000 root@74.208.207.251
```

then open `http://localhost:5173` - `localhost`, not `127.0.0.1`, because
the UI calls the API at `http://localhost:8000/api/v1` and the session
cookie only travels when the two hostnames agree.

The API runs under `cmweb.settings.dashboard`, a dev mode for plain HTTP
through the tunnel: no SSL redirect, no HSTS, no `Secure`-only cookies, and
only the tunnelled `:5173` origin trusted for CORS/CSRF. `prod.py` is
untouched. `start` never kills anything: if a port is held by a process it
did not start, it names the holder and exits non-zero. Logs are appended to
`.dashboard/{api,ui,worker}.log` (gitignored). `DASHBOARD_API_PORT` /
`DASHBOARD_UI_PORT` move both servers, e.g. to run a second copy beside a
running one; the printed tunnel command follows them. tmux is installed with
apt only if missing, and `start` says so when it does.

### Review, revisions and the research chain

A production moves through seven steps in the Studio - Idea, Research,
Direction, Assets, Production, Review, Publish - derived from artefacts on
disk, never from a separate progress record.

- **Request changes** (`POST /api/v1/projects/{id}/revisions/`
  `{feedback, areas[], expected_digest}`; areas from `research`,
  `direction`, `visuals`, `audio`, `edit`) is the rejection that moves work
  forward: `scripts.project.start_revision()` records the rejection, moves
  the rejected cut (and only the named areas) into `revisions/<n>/`, hands
  the reviewer's words to the creative prompts as notes they must address,
  and the view starts Produce. Everything not named is reused. A plain
  **Reject** still exists and only records the decision.
- Recording a visual or audio grade re-evaluates the gate
  (`reevaluate_gate()`, also `POST .../gate/`), so a grade no longer leaves
  every decision refused as "stale" until a re-render.
- Research is a cost-ordered chain (`SEARCH_PROVIDER`, see `.env.example`):
  SearXNG and Brave first (free; the YouTube Data API is disabled in code by
  `scripts/youtube_guard.py`, and no setting enables it), keyless Wikipedia as
  background reference only, then any explicitly named paid provider last.
  Failing providers cool down (`.runtime/provider_health.json`); paid calls
  are estimated into `.runtime/provider_spend.jsonl` and refused past
  `DAILY_SPEND_LIMIT_USD`. The writing model chain (`LLM_PROVIDER`, optional
  `OLLAMA_URL`) follows the same rules, and the creative stage no longer
  calls the model when every field it would write already exists.

## Owner media and editable assembly

Existing owner-provided media is a valid production input. The recursive,
reference-only catalog supports stills, footage and audio; it records technical
inspection separately from content annotations and rights. It never modifies
or copies originals. Content hashes connect the same asset across machines.

```bash
./content-machine media scan /path/to/assets
./content-machine media list --kind video --query 'forest calm'
./content-machine media check
```

The Dreamdrip originals are on the owner's Linux HP under
`~/Videos/dreamdrip/assets/`, not this VPS. Scan there and transfer its small
inventory first; stage only selected media for VPS productions. Inventory
merge preserves remote machine identity and does not pretend remote files are
available locally.

`import-media` creates a new still-image/audio project from catalog IDs;
`--allow-unverified-audio` is available only for a private review bootstrap
and keeps the publication gate blocked. `run` uses the existing render/QC/
package path. `kdenlive` lowers the resolved scene edit to an editable native
Kdenlive project (needs `melt` and the frei0r plugins: on Debian/Ubuntu
`apt install melt frei0r-plugins`; verified with MLT 7.22), verifies it through MLT, and renders a review MP4. Selected
source bundles are request-scoped and hash-verified before staging; originals
remain on the HP.

See [editing and ingestion](docs/editing-and-ingestion.md) for local commands,
rights fields, the tested bootstrap boundary, Kdenlive/MLT research, the
recommended worker architecture, and the remaining production acceptance tests.

## Finding pictures and footage

One workflow ranks every way a storyboard shot can get its picture: media
already in the library, stock photography and footage, and a new generation.
Nothing is downloaded, generated or spent by searching.

```bash
./content-machine assets status                       # providers, GPU, autonomy level
./content-machine assets search <video-id> s03        # rank options for one shot
./content-machine assets search <video-id> s03 --more --query "river stream"
./content-machine assets select <video-id> s03 <candidate-id> --actor you   # asks first
./content-machine assets select <video-id> s03 <candidate-id> --actor you --approve
./content-machine assets regenerate <video-id> s03 --actor you [--seed N] [--run]
./content-machine assets sources <video-id>           # who each picture belongs to
```

In the workspace this is the "Find a picture for each shot" panel under Media.

**Sources.** The library is searched first, and a strong approved match skips
the stock search (`--more` searches anyway). Stock comes from the official
APIs of Pexels (photos and footage), Pixabay (photos, illustrations, footage)
and Unsplash (photos); a provider is used only when its key is in `.env`:

```
PEXELS_API_KEY=         PIXABAY_API_KEY=
STOCK_PROVIDERS=pexels,pixabay,unsplash      # optional order / subset
```

Unsplash is optional and **off**: a key alone does not enable it. Its
`UNSPLASH_ACCESS_KEY` is used only when `UNSPLASH_ENABLED=1` is also set, which
should wait until Unsplash's production API access and usage requirements
(hotlinking, download tracking, attribution wording) have been verified.
Until then it reports "off for now" and makes no request.

Responses are cached for 24 hours, rate-limit headers are honoured and a limit
puts the provider on a cooldown (kept on disk, so it survives restarts) rather
than being retried; one provider failing never stops the others. Downloads come
only from the provider's own hosts. Unsplash downloads are reported to
Unsplash as its API terms require. There is no scraping.

**Generation** is planned, not run, by a search: the candidate carries the
scene's prompt, negative prompt, seed and a 768x432 request (the verified size
for the 3GB card). Choosing it hands the scene to the ordinary `scenes` stage;
if the GPU is off the choice is recorded as *deferred* and everything else
continues. `regenerate` re-rolls one scene's seed without touching the others.
Cloud (metered) generation is shown as blocked and never runs unless a person
enables that provider the way they already must.

**Ranking.** Every candidate is scored on the same nine factors (scene match,
subject, visual direction, aspect/resolution, technical quality, motion, licence,
cost, reuse), with a confidence, the limits of the evidence, and alternatives.
Pixels are measured only where a file exists (`qc.assess_image`, the perceptual
palette check); a CLIP similarity is shown as advisory. A reusable match within
10 points of a fresh generation is recommended over it; a clearly better
generation still wins.

**Rights.** A stock candidate carries the provider's licence, terms link,
creator, source page, retrieval date and restrictions, and is **not** cleared:
`commercial_use` stays false until a person approves first use (an ambiguous
record needs a written reason; terms that rule use out cannot be approved).
Approval is the one step that downloads. After that the asset is an ordinary
library asset, reused without asking while the approval still covers the use
(`asset_licensing.approval_covers`: same licence and terms reference, commercial
and modified use allowed, redistribution only inside the video, any required
credit available), pinned to the scene, and its record travels to `storyboard.json`, `publication_package.json` (`visual_sources`,
`source_attributions_required`, `output/visual_credits.txt`), the Review Center
and the Kdenlive archive (`*-editable-provenance.json`,
`*-visual-credits.txt`).

**Credits are automatic and fail closed.** The credit lines the licences
require are appended to the description in `publication_package.json`
(`description`, with the block alone in `description_credits`; the editorial
`metadata.description` is not rewritten). A required credit with no text, an
external source whose requirement is not recorded, or credits that push the
description past 5000 characters block review (`gate_blockers`). Courtesy
credits (Pixabay) stay in `visual_credits.txt` only.

**Autonomy.** The approval level is a table in `scripts/asset_licensing.py`.
`supervised` is active. `graduated` is defined but disabled
(`VISUAL_ASSET_AUTONOMY=graduated` is refused and falls back): it would reuse a
previously approved asset without asking only where `approval_covers` holds for
the new use, and it never waives approval of media that is new to the library.

## Not built yet

Deliberately unimplemented, in dependency order:

- **Diffusion on this host** — still not viable, and deliberately not
  attempted: no GPU (`nvidia-smi` absent), 4 CPU cores, 3.8 GB RAM. The
  answer is not to shrink a model onto this box but to route the work
  elsewhere — see [Generation](#generation). The ComfyUI adapter is built and
  verified against a real ComfyUI instance; it needs only `COMFYUI_URL`
  pointed at a machine that has a GPU.
- **1080p on the GPU worker** — the real path is verified end to end (VPS
  queue → SSH tunnel → PC worker → its own ComfyUI → DreamShaper on a GTX
  1060 3GB → verified upload → `SUCCEEDED`), but only at 512x512. The
  workflow template feeds `%width%`/`%height%` straight into
  `EmptyLatentImage`, so `worker enqueue <video-id>`, which takes 1920x1080
  from the video spec, is still untried on this card and not expected to fit
  in 3 GB. Rendering small and upscaling belongs in the workflow graph, not
  in the enqueued dimensions — those are part of the job digest that makes
  the result reusable.
- **Automatic deferral to the worker** — `visuals` still fails when depicted
  imagery is required and no synchronous provider can produce it; queueing
  the work for the PC is a deliberate `worker enqueue` rather than something
  the pipeline decides on its own. Wiring it into the routing failure path
  changes what a failed `visuals` run means, which is a decision, not an
  omission.
- **A depicted-imagery route that needs no GPU** — built: the `gemini`
  provider. Off by default; `GEMINI_IMAGE_ENABLED=1` is the deliberate opt-in
  to spending. Until you enable it (or point `COMFYUI_URL` at a GPU), the 18
  of 20 concepts with `procedural_visuals_acceptable=false` stop at asset
  generation, because procedural plates cannot satisfy them and nothing else
  can run here.
- **External image API** — the adapter exists and is disabled. Its
  request/response shape is generic; confirm it against your chosen vendor
  before enabling, since that is the point where spending starts.
- **AI script/title/description generation** — `generate.py` shows the
  provider pattern; wiring it into `metadata.json` costs API credits, so it
  is left off by default.
- **YouTube publishing** — intentionally absent. The pipeline stops at
  `READY_FOR_REVIEW` with a complete package; publishing stays a human step.
- **Analytics** — `publication_package.json` reserves `publish.publication_id`
  and the `experiment` block in `metadata.json` records cost/duration, so
  real data can be attached later. No performance data is fabricated.
