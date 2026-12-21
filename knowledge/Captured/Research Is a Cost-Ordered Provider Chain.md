---
title: "Research Is a Cost-Ordered Provider Chain"
type: decision
confidence: UNVERIFIED
captured_at: 2026-10-08T03:41:16.997342+00:00
contributor: "claude"
evidence: "scripts/subject_research.py FallbackSearchProvider; scripts/provider_health.py; scripts/research.py REFERENCE_PROVIDERS; tests/test_subject_research.py SearchChainTest; 2026-10-08 runs where Anthropic credit was exhausted"
tags:
  - knowledge/captured
  - knowledge/decision
---

# Research Is a Cost-Ordered Provider Chain

**Search and writing-model calls go through chains that try free and self-hosted providers first, cool failing ones down, cap estimated paid spend per day, and keep an encyclopedia to background reference rather than competitor evidence.**

Research was a single named paid provider, so an exhausted Gemini quota or an empty Anthropic balance meant no research at all, retried on every query. The [[Research Brief Is the Project's Creative Input]] decision only pays off if research can actually run.

`SEARCH_PROVIDER` now selects a chain: self-hosted SearXNG, then the free tiers of Brave and the YouTube Data API, then keyless Wikipedia, and only then a paid provider - and a paid one only when it is named. This keeps the [[Autonomy Boundaries]] rule that money is never spent by accident: unset still means off, and an unknown name fails closed. A provider that fails is cooled down for minutes (throttling) or hours (credit, quota, auth) in `.runtime/provider_health.json`; paid calls are estimated into a spend ledger and refused past `DAILY_SPEND_LIMIT_USD`. The writing-model chain (`LLM_PROVIDER`, optional `OLLAMA_URL`) follows the same rules, the way [[Remote GPU Work Is a Queue, Not a Provider]] keeps the PC optional.

Wikipedia answers "what is this subject", not "what do competing videos do". Its results are filed as background on the concept, looked up by exact article title from the brief's own likes, and an artefact made only of them says `reference_only`. Competitor findings that feed [[Research Findings Set Pacing, Movement and Sound, Not Just Words]] still need a web or YouTube source; full-text encyclopedia search returned sitcoms and albums for template queries, which is why it was not allowed to answer them.

## Evidence

- scripts/subject_research.py FallbackSearchProvider; scripts/provider_health.py; scripts/research.py REFERENCE_PROVIDERS; tests/test_subject_research.py SearchChainTest; 2026-10-08 runs where Anthropic credit was exhausted

## Related

- [[Research Brief Is the Project's Creative Input]]
- [[Research Findings Set Pacing, Movement and Sound, Not Just Words]]
- [[Autonomy Boundaries]]
- [[Remote GPU Work Is a Queue, Not a Provider]]

*Captured 2026-10-08T03:41:16.997342+00:00 by claude. Confidence: UNVERIFIED.*
