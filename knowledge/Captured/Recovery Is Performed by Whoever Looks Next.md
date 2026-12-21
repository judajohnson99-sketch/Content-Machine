---
title: "Recovery Is Performed by Whoever Looks Next"
type: decision
confidence: VERIFIED
captured_at: 2026-10-11T13:23:27.593932+00:00
contributor: "content-machine-agent"
evidence: "scripts/worker.py (recover_due, reap, jobs_for_project, depicted_readiness); webapp/apps/engine/services/workers.py; tests/test_worker.py RecoveryOnReadTests 2026-10-11"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Recovery Is Performed by Whoever Looks Next

**Abandoned GPU work is reclaimed by the read paths as well as by worker requests, because the control plane sees no requests at all while the workstation is away - which is exactly when a dropped lease needs returning to the queue.**

The queue has no background timer: recovery is a duty performed by whatever
happens next. That was implemented as a reap at the top of every
control-plane request, which is sufficient while the workstation is dialling
in and *nothing at all* while it is off - and a render abandoned mid-flight
is abandoned precisely because the machine went away. The job sat in
`CLAIMED` for as long as the absence lasted, and the dashboard went on
reporting it in flight.

So the read paths recover too. `jobs_for_project()` and
`depicted_readiness()` call `recover_due()`, and the web layer's queue
adapter does the same before listing. This is not the web layer deciding
anything: `reap()` is the queue's own recovery, its transitions are recorded
with actor `control-plane`, and the attempt was already counted when the job
was claimed, so `max_attempts` still binds and nothing can loop.

An in-process throttle (`WORKER_RECOVER_SECONDS`, 15s by default) keeps a
dashboard that polls several panels a second from taking the queue lock on
every read. It delays recovery; it never skips it, because the next read
past the interval performs it. The stamp lives in memory only - a restart
recovers on its first read - keeping the rule that nothing about liveness or
recovery is ever persisted.

The one hazard is the queue lock, which must never nest: a read path that
reaped from inside a critical section would wait on itself forever. An AST
walk over `scripts/worker.py` confirms no lock-holding function reaches the
recovery path, and that check is cheap to repeat when the module changes.

## Evidence

- scripts/worker.py (recover_due, reap, jobs_for_project, depicted_readiness); webapp/apps/engine/services/workers.py; tests/test_worker.py RecoveryOnReadTests 2026-10-11

## Related

- [[Remote GPU Work Is a Queue, Not a Provider]]
- [[A Worker Is Given Work Only While It Affirms the Capability]]

*Captured 2026-10-11T13:23:27.593932+00:00 by content-machine-agent. Confidence: VERIFIED.*
