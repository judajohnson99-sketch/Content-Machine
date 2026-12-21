---
title: "Niche Format and Style Are an Editable Profile"
type: decision
confidence: VERIFIED
captured_at: 2026-10-08T08:43:09.214806+00:00
contributor: "content-machine-agent"
evidence: "scripts/creative_profile.py; tests/test_creative_profile.py; browser verification 2026-10-08 on a coffee explainer and a Dreamdrip import"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Niche Format and Style Are an Editable Profile

**Every production carries a creative profile - niche, format, audience, competitor search, factual subject and style (look, sound, tone, pacing, editing) - inferred from the goal, editable in the dashboard, stored on the production's own concept, and applied by the next Produce.**

A [[A Production Starts From a Goal Not a Catalogue Entry|goal-derived production]] used to carry its niche and style implicitly, and a production with no linked concept (an import, an early test) could not be researched at all ("no concept linked"). The profile makes both explicit, through `scripts/creative_profile.py`:

- **Where it lives.** On the production's concept, the document every stage already reads: `niche`, `content_format`, `target_audience`, `search_queries`, `research_subject`, `visual_concept`, `audio_concept` and `creative_style` (tone, pacing, editing). No parallel store.
- **No concept is not a dead end.** One is *adopted* from the production's own title, description and audience (`derived_from_project`), with fail-closed defaults; only a production that says nothing about itself asks the creator for a niche, so [[Every Production Is Researched|research]] never runs against a guess nobody made.
- **Shared concepts are forked.** Editing a production built from a [[Reference Catalogue Is a Channel Preference|catalogue concept]] gives it its own copy; siblings and the catalogue are untouched.
- **Edits record what they invalidate** (`metadata.profile_pending`): niche, format, search or subject re-run research; anything creative forces the brief; look, subject, niche or format rebuild the scene plan, and the storyboard withdraws still-queued GPU jobs no scene uses any more. Pacing alone keeps every image.
- **Style becomes numbers.** Pacing scales shot length and editing sets dissolve length through the same directive path research uses. A style the creator saved overrides research; an inferred one only fills what research left unsaid; a concept written before styles existed keeps the edit it always had.

Two failures this closed, both found live: a catchy title ("The Science of Roast") sent subject research to roast potatoes, so derivation now writes a plain `research_subject` and a title-derived query gets the niche's words appended; and the derivation prompt told the model depicted imagery was rarely available, so a coffee explainer was planned as abstract gradients. The prompt now states what this host can actually make ([[Depicted Imagery Defers to the GPU Queue|an enrolled GPU worker means depicted imagery]]).

## Evidence

- scripts/creative_profile.py; tests/test_creative_profile.py; browser verification 2026-10-08 on a coffee explainer and a Dreamdrip import

## Related

- [[A Production Starts From a Goal Not a Catalogue Entry]]
- [[Every Production Is Researched]]
- [[Competitor Evidence Keeps Its Basis]]
- [[Reference Catalogue Is a Channel Preference]]
- [[Depicted Imagery Defers to the GPU Queue]]
- [[Scene Prompts Are Compiled From Structured Direction Not Written]]

*Captured 2026-10-08T08:43:09.214806+00:00 by content-machine-agent. Confidence: VERIFIED.*
