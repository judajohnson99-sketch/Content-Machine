"""The integration contract: what an outside orchestrator may ask of this
studio, and what stays here.

Content Machine runs on its own and will keep doing so. This module exists
so another system - NeuroSpace, governed by MAGI - can discover what this
host can do, delegate work to it, and audit the result without reading this
repository's internals or re-implementing its gates.

Three rules shape it:

* **Description, never a second truth.** Capabilities come from
  ``experiment.host_capabilities()``, limits from the modules that enforce
  them, operations from the routes that already exist. Nothing here decides
  anything; a reader that disagrees with the running system is out of date,
  and the system wins.
* **Versioned.** ``CONTRACT_VERSION`` is ``major.minor``. A minor bump adds
  fields or operations. A major bump removes or renames one, and an
  orchestrator that cannot parse the major version it is handed should
  refuse to drive this host rather than guess.
* **Non-intrusive.** Reading the contract contacts nothing, spends nothing
  and changes nothing. An orchestrator that never calls it sees a studio
  that behaves exactly as before.

What it deliberately does not do: grant an external system any authority it
does not already have over HTTP, move an approval out of human hands, or
describe NeuroSpace features that do not exist here yet.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import audio  # noqa: E402
import experiment  # noqa: E402
import provider_health  # noqa: E402
import subject_research  # noqa: E402
import worker  # noqa: E402

# major.minor - see the module docstring for what each bump means.
CONTRACT_VERSION = "1.0"

PRODUCT = "content-machine"
API_PREFIX = "/api/v1"

# Cost classes an orchestrator can budget against without knowing providers.
FREE = "free"                 # local compute and free APIs only
LOCAL_GPU = "local-gpu"       # needs the enrolled GPU worker; free but waits
METERED = "metered"           # may spend money, and only when enabled


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- Operations ------------------------------------------------------------
#
# One row per thing an orchestrator can ask for. `approval` says who may
# decide the step is finished, and is the field that matters most to a
# governance layer: "self" steps are safe to delegate and retry, "human"
# steps end at a gate a machine may not pass.

OPERATIONS = [
    {
        "id": "project.create_from_goal",
        "summary": "Turn a plain-language goal into a concept, a project and "
                   "a research brief.",
        "http": {"method": "POST", "path": f"{API_PREFIX}/projects/from-goal/"},
        "cli": "./content-machine goal \"<sentence>\"",
        "mutates": True,
        "cost": METERED,
        "approval": "self",
        "idempotency": None,
    },
    {
        "id": "project.research",
        "summary": "Source findings for a production from the configured "
                   "search chain; mandatory before produce.",
        "http": {"method": "POST", "path": f"{API_PREFIX}/projects/<video_id>/research/"},
        "cli": "./content-machine research <video-id>",
        "mutates": True,
        "cost": METERED,
        "approval": "self",
        "idempotency": "client_request_id",
    },
    {
        "id": "project.produce",
        "summary": "Run the pipeline to the review gate: creative, "
                   "storyboard, assets, audio, render, QC, package.",
        "http": {"method": "POST", "path": f"{API_PREFIX}/projects/<video_id>/produce/"},
        "cli": "./content-machine produce <video-id>",
        "mutates": True,
        "cost": LOCAL_GPU,
        "approval": "human",
        "idempotency": "client_request_id",
    },
    {
        "id": "project.status",
        "summary": "Per-stage state, gate blockers and the last run's reason.",
        "http": {"method": "GET", "path": f"{API_PREFIX}/projects/<video_id>/status/"},
        "cli": "./content-machine status <video-id>",
        "mutates": False,
        "cost": FREE,
        "approval": None,
        "idempotency": None,
    },
    {
        "id": "project.gate",
        "summary": "What stands between this production and publication, and "
                   "which claims only a person may make.",
        "http": {"method": "GET", "path": f"{API_PREFIX}/projects/<video_id>/gate/"},
        "cli": "./content-machine blockers <video-id>",
        "mutates": False,
        "cost": FREE,
        "approval": None,
        "idempotency": None,
    },
    {
        "id": "review.decide",
        "summary": "Approve or reject a production. A person's decision; "
                   "rejection starts a revision.",
        "http": {"method": "POST",
                 "path": f"{API_PREFIX}/projects/<video_id>/review-decisions/"},
        "cli": None,
        "mutates": True,
        "cost": FREE,
        "approval": "human",
        "idempotency": None,
    },
    {
        "id": "gpu.enqueue",
        "summary": "Queue a depicted-image render for the enrolled GPU "
                   "worker. Waits when the machine is off.",
        "http": {"method": "POST", "path": f"{API_PREFIX}/system/gpu-jobs/"},
        "cli": "./content-machine worker enqueue --prompt \"...\"",
        "mutates": True,
        "cost": LOCAL_GPU,
        "approval": "self",
        "idempotency": "request digest (the job id is derived from it)",
    },
    {
        "id": "gpu.jobs",
        "summary": "Queue contents with each job's state, wait reason, "
                   "attempts and audit trail.",
        "http": {"method": "GET", "path": f"{API_PREFIX}/system/gpu-jobs/"},
        "cli": "./content-machine worker jobs",
        "mutates": False,
        "cost": FREE,
        "approval": None,
        "idempotency": None,
    },
    {
        "id": "system.readiness",
        "summary": "What this host can do right now: providers, narration, "
                   "GPU worker readiness, spend against budget.",
        "http": {"method": "GET", "path": f"{API_PREFIX}/system/readiness/"},
        "cli": "./content-machine experiment capabilities",
        "mutates": False,
        "cost": FREE,
        "approval": None,
        "idempotency": None,
    },
    {
        "id": "knowledge.query",
        "summary": "Ask the durable knowledge vault a question; returns "
                   "ranked notes, never run state.",
        "http": None,
        "cli": "./content-machine knowledge query \"<question>\"",
        "mutates": False,
        "cost": FREE,
        "approval": None,
        "idempotency": None,
    },
]

# --- Boundaries ------------------------------------------------------------
#
# The refusals. Each is enforced in code, not by convention, and each names
# where - so a governance layer can verify rather than trust.

BOUNDARIES = [
    {
        "rule": "An external system may not claim an asset is production-grade.",
        "detail": "provenance.images.production_grade is set only by a person. "
                  "Code may establish the negative. An absent claim blocks "
                  "review rather than passing it.",
        "enforced_in": "scripts/project.py (gate_blockers)",
    },
    {
        "rule": "Approval stays with the human.",
        "detail": "READY_FOR_REVIEW is the end of machine authority. No "
                  "delegated task may approve a production, and rejection "
                  "starts a revision rather than discarding the work.",
        "enforced_in": "webapp/apps/review",
    },
    {
        "rule": "The gate is fail-closed.",
        "detail": "An absent claim blocks. 'Nobody decided' is never read as "
                  "'no objection'.",
        "enforced_in": "scripts/project.py (gate_blockers)",
    },
    {
        "rule": "A worker may not declare its own job succeeded.",
        "detail": "Workers report progress; the control plane verifies the "
                  "uploaded bytes against the manifest before anything is "
                  "published. Every transition is table-driven and appended "
                  "to the job's audit log.",
        "enforced_in": "scripts/worker.py (WORKER_REPORTABLE, TRANSITIONS)",
    },
    {
        "rule": "Capability is verified, not assumed.",
        "detail": "A worker is given GPU work only while its own recent "
                  "heartbeat affirms the capability the job needs. Liveness "
                  "is derived from heartbeat age and never stored.",
        "enforced_in": "scripts/worker.py (capability_verified, claim)",
    },
    {
        "rule": "Paid providers stay last and off by default.",
        "detail": "An unattended run cannot start spending because something "
                  "local hiccoughed; free providers are tried first and a "
                  "paid one runs only when named, inside a daily budget.",
        "enforced_in": "scripts/subject_research.py, scripts/provider_health.py",
    },
    {
        "rule": "Licensing is verified, not assumed.",
        "detail": "Audio whose rights cannot be established is refused, not "
                  "silently used.",
        "enforced_in": "scripts/audio.py, scripts/project.py",
    },
    {
        "rule": "No hard-coded endpoints or secrets.",
        "detail": "COMFYUI_URL unset means 'the PC is off'. Nothing defaults "
                  "a remote machine to localhost.",
        "enforced_in": "scripts/generation.py, scripts/worker.py",
    },
    {
        "rule": "Operational truth is not in the knowledge graph.",
        "detail": "experiments/concepts.json and projects/<id>/metadata.json "
                  "stay authoritative. No code path reads run state out of a "
                  "graph, and the vault holds durable knowledge only.",
        "enforced_in": "scripts/knowledge.py",
    },
]

# Where the trails are. An orchestrator that has to answer "who did this and
# when" reads these rather than inferring from logs.
AUDIT_TRAILS = [
    {"subject": "GPU job lifecycle",
     "where": "jobs/queue/<job_id>.json -> transitions[]",
     "http": f"{API_PREFIX}/system/gpu-jobs/",
     "contents": "every state change with actor, timestamp, attempt and detail"},
    {"subject": "Per-production state and provenance",
     "where": "projects/<video_id>/metadata.json",
     "http": f"{API_PREFIX}/projects/<video_id>/",
     "contents": "stage status, provenance claims, who set them"},
    {"subject": "Review decisions and revisions",
     "where": "projects/<video_id>/metadata.json -> review",
     "http": f"{API_PREFIX}/projects/<video_id>/review-decisions/",
     "contents": "approve/reject with reviewer, notes and the revision raised"},
    {"subject": "Delegated stage runs",
     "where": "webapp database table pipeline_pipelinerun",
     "http": f"{API_PREFIX}/projects/<video_id>/pipeline-runs/",
     "contents": "stage, client_request_id, celery task, outcome - coordination "
                 "state only, never a mirror of project truth"},
    {"subject": "Provider spend and health",
     "where": ".runtime/provider_spend.jsonl, .runtime/provider_health.json",
     "http": f"{API_PREFIX}/system/readiness/",
     "contents": "estimated spend per call against the daily limit, and each "
                 "provider's cooldown after a failure"},
    {"subject": "Durable knowledge",
     "where": "knowledge/ (Obsidian vault)",
     "http": None,
     "contents": "decisions, constraints and findings, human-readable, "
                 "one-way derived into its own graph"},
]


def limits():
    """The enforced ceilings, read from the modules that enforce them."""
    return {
        "worker": {
            "online_window_seconds": worker.online_seconds(),
            "stale_window_seconds": float(worker._env_number(
                "WORKER_STALE_SECONDS", worker.DEFAULT_STALE_SECONDS)),
            "lease_seconds": worker.lease_seconds(),
            "heartbeat_seconds": worker.heartbeat_seconds(),
            "max_attempts_default": worker.DEFAULT_MAX_ATTEMPTS,
            "max_asset_bytes": worker.max_asset_bytes(),
            "verifiable_capabilities": dict(worker.VERIFIABLE_CAPABILITIES),
        },
        "spend": provider_health.spend_summary(),
        "concurrency": {
            "per_project": "one mutating stage at a time (project_lock)",
            "celery_workers": int(os.environ.get("CELERY_WORKER_CONCURRENCY", "2")),
        },
    }


def capabilities():
    """What this host can do now. Configuration and disk only, no probes."""
    host = experiment.host_capabilities()
    return {
        "depicted_image_providers": host["depicted_image_providers"],
        "procedural_images": host["procedural_images"],
        "depicted_imagery": host["depicted_imagery"],
        "remote_gpu": {k: v for k, v in host["remote_gpu"].items()
                       if k in ("state", "detail", "worker_id", "queue")},
        "research": {
            "available": host["search_available"],
            "active_provider": host["search_provider"],
            "chain": host["search_chain"],
        },
        "narration": audio.narration_status(),
        "llm": host["llm"],
    }


def build(include_capabilities=True):
    """The whole contract. ``include_capabilities=False`` gives the static
    half - what this build can ever do - with no host-specific state."""
    document = {
        "contract_version": CONTRACT_VERSION,
        "product": PRODUCT,
        "generated_utc": utc_now(),
        # Content Machine is not a NeuroSpace component. It works with no
        # orchestrator present, and says so where an integrator will read it.
        "independent": True,
        "api_prefix": API_PREFIX,
        "authentication": {
            "scheme": "session cookie (single owner)",
            "login": f"{API_PREFIX}/auth/session/",
            "note": "Every route but login requires an authenticated session. "
                    "There is no machine token: an orchestrator holds a "
                    "session the owner granted it.",
        },
        "operations": OPERATIONS,
        "cost_classes": {
            FREE: "local compute and free APIs only",
            LOCAL_GPU: "needs the enrolled GPU worker; costs nothing and "
                       "waits when the machine is off",
            METERED: "may spend money, and only when the owner enabled a "
                     "paid provider; bounded by the daily limit",
        },
        "approval_model": {
            "self": "the studio finishes the step on its own",
            "human": "the step ends at a gate only a person may pass",
        },
        "boundaries": BOUNDARIES,
        "audit_trails": AUDIT_TRAILS,
        "limits": limits(),
        "knowledge": {
            "vault": "knowledge/",
            "query": "./content-machine knowledge query \"<question>\"",
            "context": "./content-machine knowledge context \"<task>\"",
            "note": "Durable knowledge only. Run state lives in "
                    "projects/<id>/metadata.json and experiments/concepts.json.",
        },
    }
    if include_capabilities:
        document["capabilities"] = capabilities()
    return document


def _print_human(document):
    print(f"{document['product']} integration contract "
          f"v{document['contract_version']}  ({document['generated_utc']})")
    print(f"  api prefix     {document['api_prefix']}")
    print(f"  auth           {document['authentication']['scheme']}")
    caps = document.get("capabilities")
    if caps:
        print(f"  research       {'available' if caps['research']['available'] else 'unavailable'}"
              f" via {caps['research']['active_provider']}")
        print(f"  depicted       {caps['depicted_imagery']['state']}"
              f" ({'starts now' if caps['depicted_imagery']['starts_now'] else 'queues and waits'})")
        print(f"  narration      {'available' if caps['narration']['available'] else 'unavailable'}")
    print(f"\noperations ({len(document['operations'])})")
    for op in document["operations"]:
        gate = {"human": "human approval", "self": "self-completing", None: "read-only"}[
            op["approval"]]
        print(f"  {op['id']:<28} {op['cost']:<10} {gate}")
    print(f"\nboundaries ({len(document['boundaries'])})")
    for rule in document["boundaries"]:
        print(f"  - {rule['rule']}  [{rule['enforced_in']}]")
    print(f"\naudit trails ({len(document['audit_trails'])})")
    for trail in document["audit_trails"]:
        print(f"  {trail['subject']:<34} {trail['where']}")


def main(argv=None):
    # The same .env the web and Celery processes load, so the capabilities
    # half of the contract describes the host the dashboard describes.
    import envfile
    envfile.load_env_file()
    parser = argparse.ArgumentParser(
        prog="content-machine contract",
        description="The versioned integration contract for external "
                    "orchestration (NeuroSpace/MAGI). Reads nothing remote "
                    "and changes nothing.")
    parser.add_argument("--json", action="store_true",
                        help="emit the contract document itself")
    parser.add_argument("--static", action="store_true",
                        help="omit host-specific capabilities")
    parser.add_argument("--version", action="store_true",
                        help="print the contract version alone")
    args = parser.parse_args(argv)
    if args.version:
        print(CONTRACT_VERSION)
        return 0
    document = build(include_capabilities=not args.static)
    if args.json:
        print(json.dumps(document, indent=2))
    else:
        _print_human(document)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
