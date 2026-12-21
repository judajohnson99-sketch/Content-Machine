# Integration contract — Content Machine ↔ NeuroSpace/MAGI

Content Machine is a studio that turns a goal into a reviewable video
package. It works on its own, with no orchestrator present, and that does
not change. This document describes the seam another system can hold it by.

The machine-readable form is the authority on detail:

```
./content-machine contract              # human summary
./content-machine contract --json       # the document
./content-machine contract --static     # without this host's capabilities
GET /api/v1/system/contract/            # the same document over HTTP
GET /api/v1/system/contract/?static=1
```

`scripts/contract.py` builds it from the read models the CLI and dashboard
already use. It is a *description* of the system, never a second source of
truth: if the document and the running system disagree, the system is right
and the document is stale. Reading it contacts nothing, spends nothing and
writes nothing.

## Versioning

`contract_version` is `major.minor`, currently **1.0**.

| Change | Bump |
|---|---|
| A field or operation is added | minor |
| Wording, limits or capabilities change | nothing (they are values, not shape) |
| A field or operation is removed or renamed | major |
| An operation's `approval` becomes stricter | minor |
| An operation's `approval` becomes looser | major — it is a governance change |

An orchestrator that does not understand the major version it is handed
should refuse to drive this host rather than guess. There is no negotiation
step: the document is small enough to fetch and inspect before each
session.

## What delegation looks like

1. **Discover.** `GET /api/v1/system/contract/` for the operations and the
   gates; `capabilities` tells you what this host can do *right now* —
   whether research has a provider, whether the GPU worker is online,
   whether narration is installed.
2. **Delegate.** Call the operation's `http` route. Stage runs take a
   `client_request_id` (a UUID you generate); repeating it returns the
   existing run rather than starting a second one, so a retry after a
   dropped connection is safe.
3. **Follow.** Poll `project.status` for stage state and the last run's
   reason, `gpu.jobs` for queue progress with each job's attempts and
   transitions. Nothing needs a webhook; every answer is a read.
4. **Stop at the gate.** `project.produce` ends at `READY_FOR_REVIEW` or at
   a blocker. `project.gate` says exactly what stands in the way and which
   claims only a person may make. An orchestrator may present that to its
   human; it may not satisfy it.

### Cost classes

`free` (local compute and free APIs), `local-gpu` (needs the enrolled
worker — costs nothing and *waits* when the machine is off), `metered` (may
spend money, only when the owner enabled a paid provider, bounded by the
daily limit in `limits.spend`). A queued `local-gpu` job for an offline
machine is not a failure and consumes no retry attempt.

## What stays here

These are enforced in code, and the contract names the file for each so a
governance layer can verify rather than trust.

- **Production-grade is a human claim.** `provenance.images.production_grade`
  is set only by a person. Code may establish the negative. An absent claim
  blocks review.
- **Approval stays with the human.** `READY_FOR_REVIEW` is the end of
  machine authority. Rejection starts a revision rather than discarding
  work.
- **The gate is fail-closed.** "Nobody decided" is never read as "no
  objection".
- **A worker may not declare its own job succeeded.** The control plane
  re-verifies uploaded bytes against the manifest; every transition is
  table-driven and appended to the job's audit log.
- **Capability is verified, not assumed.** GPU work goes only to a worker
  whose own recent heartbeat affirms the capability the job needs.
- **Paid providers stay last and off by default.**
- **Licensing is verified, not assumed.**
- **No hard-coded endpoints or secrets.** `COMFYUI_URL` unset means "the PC
  is off".
- **Operational truth is not in the knowledge graph.**

## Audit trails

`audit_trails` in the document lists, for each subject, the file that holds
it and the endpoint that serves it: GPU job lifecycle (`transitions[]` with
actor, timestamp, attempt and detail), per-production state and provenance,
review decisions and revisions, delegated stage runs (coordination state
only), provider spend and health, and the durable knowledge vault.

## Authentication

Session cookie, single owner. There is no machine token: an orchestrator
holds a session the owner granted it, through
`POST /api/v1/auth/session/`. Everything but login requires it. Adding a
scoped machine credential is a deliberate future change and would be a
minor version bump with a new `authentication.scheme`.

## Out of scope, deliberately

- No NeuroSpace code, repository or dependency here. Nothing imports MAGI;
  nothing requires it to run.
- No speculative orchestration features: there is no task-negotiation
  protocol, no capability *advertisement* to a registry, no remote policy
  engine. When NeuroSpace needs one, it will be added against a real
  caller.
- No weakening of the review gate to make automation smoother. If an
  orchestrator needs a decision made, it needs a human.

## Related

`AGENTS.md` is the architecture map. `CLAUDE.md` holds the
non-negotiables this contract exposes. `knowledge/` is the durable
knowledge vault — `./content-machine knowledge query "<question>"`.
