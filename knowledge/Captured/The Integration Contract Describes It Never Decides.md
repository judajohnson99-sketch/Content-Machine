---
title: "The Integration Contract Describes, It Never Decides"
type: decision
confidence: VERIFIED
captured_at: 2026-10-11T13:23:49.070583+00:00
contributor: "content-machine-agent"
evidence: "scripts/contract.py; webapp/apps/system/views.py ContractView; docs/NEUROSPACE_CONTRACT.md; tests/test_contract.py (16 tests); webapp apps/system 22 tests 2026-10-11"
tags:
  - knowledge/captured
  - knowledge/decision
---

# The Integration Contract Describes, It Never Decides

**Content Machine publishes a versioned, read-only integration contract for external orchestration (NeuroSpace/MAGI) built from its existing read models; it describes operations, gates, audit trails and limits, and grants no authority the HTTP API does not already give.**

NeuroSpace, governed by MAGI, will eventually drive this studio. The seam
it holds has to be discoverable without reading this repository, and
stable enough to version - but publishing a seam is also where a system
quietly loses its own rules, because an orchestrator that can ask for
anything ends up being allowed everything.

`scripts/contract.py` answers both halves. It builds one document -
`./content-machine contract [--json|--static]` and
`GET /api/v1/system/contract/` - from the read models the CLI and the
dashboard already use:

- **Operations**, each with its HTTP route and CLI equivalent, whether it
  mutates, a cost class (`free`, `local-gpu`, `metered`), its idempotency
  key, and - the field that matters to a governance layer - whether it is
  `self`-completing or ends at a `human` gate.
- **Boundaries**, each naming the file that enforces it, so a reader can
  verify rather than trust: production-grade is a human claim, approval
  stays with the human, the gate is fail-closed, a worker may not declare
  its own job succeeded, capability is verified not assumed, paid providers
  stay last and off, licensing is verified, no hard-coded endpoints,
  operational truth is not in the knowledge graph.
- **Audit trails**, **limits** read from the modules that enforce them, and
  the host's current **capabilities**.

Three properties keep it from becoming a second truth. It is derived, so a
document that disagrees with the running system is stale and the system
wins. It is inert - building it contacts nothing, spends nothing and writes
nothing, which its tests assert by forbidding `urlopen` and comparing
mtimes. And it is `independent: true`: the studio runs with no orchestrator
present, and nothing here imports or requires NeuroSpace.

Versioning is `major.minor`. Adding a field or an operation is a minor
bump; removing or renaming one is major; and *loosening* an operation's
approval requirement is deliberately a major bump, because that is a
governance change rather than an API change. The tests are what keep it
honest: every advertised operation must be real, every boundary must name a
file that exists, every read-only operation must not mutate, `produce` and
`review.decide` must still end at a human, and the limits must equal what
the enforcing modules return. See also the [[Publication Gate]], which the
contract exposes rather than restates.

## Evidence

- scripts/contract.py; webapp/apps/system/views.py ContractView; docs/NEUROSPACE_CONTRACT.md; tests/test_contract.py (16 tests); webapp apps/system 22 tests 2026-10-11

## Related

- [[Publication Gate]]
- [[A Worker Is Given Work Only While It Affirms the Capability]]
- [[Research Is a Cost-Ordered Provider Chain]]
- [[Human Review Decision Design]]

*Captured 2026-10-11T13:23:49.070583+00:00 by content-machine-agent. Confidence: VERIFIED.*
