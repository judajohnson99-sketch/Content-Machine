---
title: "Competitor Evidence Keeps Its Basis"
type: decision
confidence: VERIFIED
captured_at: 2026-10-08T08:42:54.220524+00:00
contributor: "content-machine-agent"
evidence: "scripts/youtube_intel.py; tests/test_youtube_intel.py; live runs 2026-10-08 on coffee_brewing and a Dreamdrip ambient production"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Competitor Evidence Keeps Its Basis

**YouTube competitor intelligence labels every statement measured (YouTube's numbers, thumbnail pixels), creator metadata (titles, tags) or inferred (this studio's reading), keeps comments only as aggregates, and feeds opportunities to the creative brief.**

Web search tells [[Every Production Is Researched|research]] what people *say* a niche's videos are like; the YouTube Data API says what those videos measurably *are*. `scripts/youtube_intel.py` gathers the videos a production will compete with - three searches (relevant, most viewed, recent) built from what a viewer would type, restricted to a comparable length with YouTube's own `videoDuration` filter so a long-form production is never compared with Shorts - and keeps three kinds of statement apart:

- **measured**: runtimes, views per day, engagement, views relative to channel subscribers (breakouts), recency, and thumbnail brightness/saturation/hue computed from the public thumbnail's pixels;
- **metadata**: what uploaders wrote - title structure and reused tags. True of what they wrote, not of the video;
- **inferred**: the studio's reading across those ("small channels break out here", "top thumbnails are more saturated").

Measured and metadata patterns become observations and inferred ones interpretations in the same findings artefact, so [[Research Findings Set Pacing Movement and Sound Not Just Words|production directives]] and the creative prompt read one source; the prompt leads with opportunities and never echoes tags (they name creators). Comments are read for counting only - recurring terms, requests, complaints, viewing contexts - and no comment text is stored. Nothing is downloaded: watching a competitor's video would mean ripping it, which YouTube's terms forbid, so the audiovisual inspection is the thumbnail.

It runs beside the [[Research Is a Cost-Ordered Provider Chain|web chain]] on the free quota (~310 of 10,000 units per run, cached a day across projects), and records `status.youtube_intelligence` either way. If web search fails but intelligence succeeds, research succeeds on intelligence alone; an explicitly named seed in the [[Research Brief Is the Projects Creative Input|brief]] still fails the stage if it cannot be studied. A pasted YouTube link in "Ask research" is studied the same way.

Why the length band and viewer queries matter: the first live run on a Dreamdrip production searched the niche key "adult sleep" and compared a 30-minute ambient film with 30-second Shorts about sleep deprivation. Viewer phrases ("psychedelic ambient music for sleep") plus `videoDuration=long` produced genuinely competing long-form videos.

## Evidence

- scripts/youtube_intel.py; tests/test_youtube_intel.py; live runs 2026-10-08 on coffee_brewing and a Dreamdrip ambient production

## Related

- [[Every Production Is Researched]]
- [[Research Findings Set Pacing Movement and Sound Not Just Words]]
- [[Research Is a Cost-Ordered Provider Chain]]
- [[Research Brief Is the Projects Creative Input]]
- [[YouTube Inauthentic Content Policy]]

*Captured 2026-10-08T08:42:54.220524+00:00 by content-machine-agent. Confidence: VERIFIED.*
