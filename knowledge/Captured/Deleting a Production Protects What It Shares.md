---
title: "Deleting a Production Protects What It Shares"
type: decision
confidence: VERIFIED
captured_at: 2026-10-08T07:12:11.243712+00:00
contributor: "content-machine-agent"
evidence: "scripts/project.py deletion_plan/delete_project; tests/test_project.py DeletionTest; browser deletion of a throwaway production 2026-10-08"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Deleting a Production Protects What It Shares

**Deletion is planned before it is confirmed: the dialog shows the server's plan, a derived concept another production uses is kept, library media whose only copy is inside the project is moved into the library first, queued GPU jobs are cancelled, and published or running productions are refused.**

`deletion_plan(video_id)` is the single answer behind both the confirmation dialog
(`GET /projects/{id}/deletion/`) and `delete_project`, so what a person agrees to is what
happens. It lists what is removed, what is kept and why, and which image jobs are cancelled.

Shared things are protected rather than swept up. Owner media is staged by hardlink
([[Owner Media Is Chosen Per Role and Staged Into the Production]]), so removing the
project never touches the original; a catalogue location *inside* the project may be the
only copy ([[Owner Media Is Referenced by Content Across Machines]]), so it is copied into
`library/objects` and re-pointed first. A derived concept that another production still
references stays. Open jobs on the [[Remote GPU Work Is a Queue Not a Provider]] queue are
cancelled so a worker cannot write into a deleted folder. An unreadable catalogue refuses
deletion (fail closed), as do a published production and, in the web layer, a running stage.

## Evidence

- scripts/project.py deletion_plan/delete_project; tests/test_project.py DeletionTest; browser deletion of a throwaway production 2026-10-08

## Related

- [[Owner Media Is Chosen Per Role and Staged Into the Production]]
- [[Owner Media Is Referenced by Content Across Machines]]
- [[Remote GPU Work Is a Queue Not a Provider]]

*Captured 2026-10-08T07:12:11.243712+00:00 by content-machine-agent. Confidence: VERIFIED.*
