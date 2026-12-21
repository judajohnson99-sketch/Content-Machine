---
title: "Rejection Starts a Revision"
type: decision
confidence: UNVERIFIED
captured_at: 2026-10-08T03:41:14.979667+00:00
contributor: "claude"
evidence: "scripts/project.py start_revision, reevaluate_gate; tests/test_project.py RevisionTest; browser revision of rainy-window-study-session-cozy-warm-lam-202610071923 on 2026-10-08"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Rejection Starts a Revision

**A reviewer's rejection with notes archives the cut, redoes only the named areas, feeds the notes to the creative prompts and re-produces; grading re-evaluates the gate so decisions never freeze on a stale digest.**

Rejecting a cut used to record a verdict and stop: nothing re-ran, and the [[Human Review Decision Design]] left the production stuck. Worse, recording a visual or audio grade moved the `gate_digest` the [[Publication Gate]] compares against, so both Approve and Reject were refused as "stale" until a full re-render - the freeze people saw.

Now "Request changes" is a rejection that moves work forward. `start_revision` records the rejection through the same `record_review_decision` (same human-reviewer rule, same digest check), moves the rejected render, thumbnails, QC report and package into `revisions/<n>/` together with whatever the named areas invalidate, and keeps the reviewer's words verbatim on `metadata.revisions`. The creative prompts receive those words as notes they must address. Only the named areas are redone (research, direction, visuals, audio, edit); everything else is reused by the next pass of the [[Produce Chain and Reviewable Deliverable]], which the web view starts immediately.

Clearing claims about media that is being replaced is a negative, consistent with [[Provenance and Production-Grade Claims]]: the absent claim blocks review again, and nothing on this path can grant one. Grades now call `reevaluate_gate`, which recomputes blockers and digest from disk and records them - it renders nothing and approves nothing.

## Evidence

- scripts/project.py start_revision, reevaluate_gate; tests/test_project.py RevisionTest; browser revision of rainy-window-study-session-cozy-warm-lam-202610071923 on 2026-10-08

## Related

- [[Human Review Decision Design]]
- [[Publication Gate]]
- [[Provenance and Production-Grade Claims]]
- [[Produce Chain and Reviewable Deliverable]]

*Captured 2026-10-08T03:41:14.979667+00:00 by claude. Confidence: UNVERIFIED.*
