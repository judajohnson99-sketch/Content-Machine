---
title: "Every Production Is Researched"
type: decision
confidence: VERIFIED
captured_at: 2026-10-08T07:12:11.190475+00:00
contributor: "content-machine-agent"
evidence: "scripts/project.py run_research; tests/test_project.py ResearchBriefWiringTest; live run 2026-10-08 on rainy-window, plus an on-demand question answered from sourced findings"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Every Production Is Researched

**Research is required for every production, not only goal-derived or fact-bearing ones: a missing brief is written from the concept, and research that cannot run fails the stage with its reason instead of being recorded as unnecessary.**

Earlier builds treated audience/format research as optional: a catalogue concept with no
research brief and no factual claims logged "does not require subject research" and the
dashboard showed the Research step as *skipped*. That let a film be built on nothing.

Now [[Research Is a Cost-Ordered Provider Chain]] is asked for every production.
`run_research` writes a brief from the concept when none exists (the same shape as
[[Research Brief Is Project's Creative Input]]), and any failure - no provider, every
provider down, too little sourced - fails the stage, records `status.research_error`, and
stops `produce` there. The dashboard shows the reason and a retry, never "skipped".

Research is also available on demand at every step: a creator's question is searched
(web/YouTube first, reference only as a fallback), its sourced answers join the findings
tagged with the question, and the production directives are re-derived so the answer can
change pacing and sound, as in [[Research Findings Set Pacing, Movement and Sound, Not Just Words]].
A revision that names research re-runs it, per [[Rejection Starts a Revision]].

## Evidence

- scripts/project.py run_research; tests/test_project.py ResearchBriefWiringTest; live run 2026-10-08 on rainy-window, plus an on-demand question answered from sourced findings

## Related

- [[Research Is a Cost-Ordered Provider Chain]]
- [[Research Brief Is Project's Creative Input]]
- [[Research Findings Set Pacing, Movement and Sound, Not Just Words]]
- [[Rejection Starts a Revision]]

*Captured 2026-10-08T07:12:11.190475+00:00 by content-machine-agent. Confidence: VERIFIED.*
