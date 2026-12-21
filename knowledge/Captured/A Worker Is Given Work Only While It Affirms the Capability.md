---
title: "A Worker Is Given Work Only While It Affirms the Capability"
type: decision
confidence: VERIFIED
captured_at: 2026-10-11T13:23:27.536284+00:00
contributor: "content-machine-agent"
evidence: "scripts/worker.py (capability_verified, verified_for, claim, depicted_readiness); tests/test_worker.py CapabilityVerificationTests; 133 worker tests 2026-10-11"
tags:
  - knowledge/captured
  - knowledge/decision
---

# A Worker Is Given Work Only While It Affirms the Capability

**GPU work goes to a worker only while its own recent heartbeat affirms the capability the job needs; enrolment is intent, a fresh report is evidence, and silence is treated as a refusal.**

Enrolling a machine says what it is *for*. It does not say whether it can
do that right now, and the registry record outlives the fact: a workstation
whose ComfyUI died two hours ago still has `comfyui` in its capabilities
list. Until this change the control plane read only the list and the
heartbeat age, so a machine that was powered on with its renderer down
still made a queued job read `READY_TO_CLAIM`, was announced in the
dashboard as "online with ComfyUI reachable" - a claim nobody had made -
and could claim the job and spend its attempts failing it.

Capability is now a tri-state derived on every read, exactly like liveness
in [[Remote GPU Work Is a Queue, Not a Provider]]:

- **true** - the worker's own status report affirms it, and that report is
  inside the ONLINE window.
- **false** - the worker says its renderer is not answering.
- **null** - it has not said, or what it said has aged out. This is not a
  yes. Every path that hands work over (`capable_workers`, `wait_reason`,
  `claim`) treats null like a refusal, so the job keeps its attempts and
  waits, which is what [[Depicted Imagery Defers to the GPU Queue]] already
  promises for a machine that is merely off.

Two details carry the design. Status is stamped with its own timestamp, so
a heartbeat that carries no status moves liveness forward without making an
older capability claim look fresh. And capabilities nobody can probe - a
model family like `sd15`, unlike the renderer itself - still rest on
enrolment, because there is no report for them to be stale about; the
probeable ones are listed in `VERIFIABLE_CAPABILITIES`.

The agent sends its status with the claim request, so the control plane
records it immediately before deciding: the evidence is as fresh as the ask.
Readiness gained `capability_unverified` for the honest middle state, and
the pipeline's "would a render start now" test excludes it, so work queues
instead of being handed to a machine on the strength of an old report.
This is the same fail-closed reasoning as the [[Publication Gate]]: nobody
said is never read as no objection.

## Evidence

- scripts/worker.py (capability_verified, verified_for, claim, depicted_readiness); tests/test_worker.py CapabilityVerificationTests; 133 worker tests 2026-10-11

## Related

- [[Remote GPU Work Is a Queue, Not a Provider]]
- [[Depicted Imagery Defers to the GPU Queue]]
- [[GPU Capacity Chooses the Execution Path]]
- [[Publication Gate]]

*Captured 2026-10-11T13:23:27.536284+00:00 by content-machine-agent. Confidence: VERIFIED.*
