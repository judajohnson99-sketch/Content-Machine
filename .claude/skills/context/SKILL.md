---
name: context
description: Use BEFORE substantive work in this repo - planning, editing the pipeline, answering a question about doctrine, a niche, a constraint, or a project's state. Retrieves a ranked, budget-capped context brief from the knowledge vault, the two Graphify graphs, .paul/STATE.md and projects/<id>/metadata.json, so you open two files instead of reading the corpus.
---

# Retrieve context before working

Run this first, with the task in your own words:

```bash
./content-machine knowledge context "<what you are about to do>"
```

It prints, under a hard token budget (default 1200):

- **Active state** — the current position from `.paul/STATE.md`.
- **Recent projects** — id, gate status and experiment from `projects/<id>/metadata.json`.
- **Relevant knowledge** — the top vault notes, ranked, each as a one-line
  summary plus its path. A `[~]` marker means the note was reached through the
  knowledge graph rather than by wording, so it is context, not evidence.
- **Code pointers** — `file:line` coordinates from the code graph.

## How to use the result

Read the ranked paths you actually need — usually one or two. The brief is the
index, not the answer; the notes and `metadata.json` remain authoritative.

- `--budget N` — raise it only after a truncation notice.
- `--full N` — bodies of the top N notes, when summaries are not enough.
- `--notes N` / `--code N` — widen or narrow either section.

Do not `cat` the vault, `grep -r` the repo, or read `graphify-out/obsidian/`
(800+ derived notes) to answer these questions. That is what this replaces.

## After the work lands

Persist anything durable — a decision, a measured constraint, a verified
finding — and nothing operational:

```bash
./content-machine knowledge capture --type constraint --title "..." \
  --summary "..." --evidence "..." --confidence VERIFIED --body -
./content-machine knowledge refresh   # fold it into the graph
```

Render logs, QC verdicts and job status are operational activity, not
knowledge; they belong in `projects/<id>/metadata.json`. Then update the
`## Current Position` and `## Session Continuity` blocks of `.paul/STATE.md`
(the resume file; rules in CLAUDE.md).
