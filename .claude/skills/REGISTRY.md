# Skill registry (Content Machine)

Claude Code discovers only flat `.claude/skills/<name>/SKILL.md`, so tiers are
recorded here and in name prefixes, not in subfolders. Only each skill's
name + description is loaded up front; bodies and `references/` load on demand.
Vendored skills carry no symlinks and no machine-specific paths.

## Tiers

| Tier | Purpose | Skills |
|---|---|---|
| Shared | Skill management, reusable across projects (same copies live in the MAGENTA repo) | `find-skills`, `skill-creator`, `skill-discovery` |
| Shared / web | UI work (Content Machine's `frontend/` is React 19 + Vite + Vitest) | `frontend-design`, `webapp-testing`, `web-design-guidelines`, `vercel-react-best-practices`, `vercel-composition-patterns` |
| Physics (instructions only) | `ammo-physics` |
| Third-party media | Vendored on owner request | `ffmpeg-skill` (vetted, no network); installed by explicit owner override of vetting: `hyperframes`, `hyperframes-cli`, `hyperframes-registry`, `media-use`, `remotion-to-hyperframes`, `reverse-any-video`, `slideshow`, `style-sampling`, `figma`, `effekseer-vfx`, `vfx-review` |
| Content Machine | Instructional only; each points at existing `scripts/` code, never replaces it | `cm-creative-research`, `cm-visual-direction`, `cm-image-workflow`, `cm-video-qc`, `cm-audio-production`, `cm-media-selection`, `cm-publish-gate` |

## Provenance

| Skill | Source | Commit | Licence | Local patch |
|---|---|---|---|---|
| find-skills | vercel-labs/skills `skills/find-skills` | a80e4c9 | MIT (`LICENSE.txt` included) | Added project-policy note; replaced global `-g -y` install step with vendor-and-review |
| skill-creator | anthropics/skills `skills/skill-creator` | dbd4588 | Apache-2.0 | none |
| frontend-design | anthropics/skills `skills/frontend-design` | dbd4588 | Apache-2.0 | none |
| webapp-testing | anthropics/skills `skills/webapp-testing` | dbd4588 | Apache-2.0 | none |
| vercel-react-best-practices | vercel-labs/agent-skills `skills/react-best-practices` | 063bee9 | MIT (declared in upstream README and SKILL.md; no LICENSE file upstream) | directory renamed to match `name:` |
| vercel-composition-patterns | vercel-labs/agent-skills `skills/composition-patterns` | 063bee9 | MIT (declared in upstream README and SKILL.md; no LICENSE file upstream) | directory renamed to match `name:` |
| web-design-guidelines | rules: vercel-labs/web-interface-guidelines `command.md` (fetched 2026-10-22, pinned) | main @ fetch date | MIT, (c) 2025 Vercel Labs; text in `references/LICENSE-web-interface-guidelines.txt` | `SKILL.md` rewritten here: the upstream wrapper (vercel-labs/agent-skills, no licence file) is not redistributed, and live fetching is removed |
| ffmpeg-skill | kajisho5/ffmpeg-skill (root `SKILL.md`, `scripts/`, `templates/`, `references/`, `docs/contract.md`, as its npm `files` list ships) | 041d3f3 | MIT (`LICENSE` included) | none. Scripts read: stdlib only, local ffmpeg/ffprobe, `-protocol_whitelist file`, refuses URL inputs, no remote fetches or credentials. Star count not verifiable from this session. Its broad trigger overlaps `cm-video-qc`/`cm-audio-production`: pipeline stages still go through `scripts/` and `./content-machine`, this skill is for ad-hoc edits only |
| hyperframes, hyperframes-cli, hyperframes-registry, media-use, remotion-to-hyperframes, reverse-any-video, slideshow, style-sampling, figma | heygen-com/hyperframes `skills/*` (`community/` not vendored; it installs on demand) | 5cbd5ef | Apache-2.0 (`LICENSE` copied into each) | none. **Fails the vetting policy; installed 2026-12-15 on explicit owner override.** `scripts/plugin-cli.mjs` runs `npx hyperframes`, which with no plugin manifest pulls the newest CLI from npm on every run; `events` sends a usage beacon to HeyGen (SKILL.md says to ask first); `usage` reads the coding tool's sign-in file (asks consent first); `media-use` can call paid HeyGen/Gemini services. Not part of the pipeline's render path |
| effekseer-vfx, vfx-review | kanaworksai-hue/effekseer-vfx-skill `skills/*` | b0eea10 | MIT (`LICENSE`; `scripts/effekseer_ai/LICENSE` MIT) | none. **Fails the vetting policy; installed 2026-12-15 on explicit owner override.** `scripts/setup.sh` downloads ~250 MB (Effekseer Core, .NET) into `~/.cache/effekseer-vfx` (SKILL.md says to ask first); build/render need macOS ARM or Windows plus Godot 4. Game VFX, not part of the pipeline |
| ammo-physics | instructions written here; documents kripken/ammo.js (library not vendored) | c8779e6 | skill: project; ammo.js: zlib | n/a |
| skill-discovery, cm-* | written here with skill-creator conventions | n/a | project | n/a |

Upstream scripts were read before install (skill-creator: `claude -p`
subprocess and a localhost viewer; webapp-testing: local subprocess launcher;
no remote fetches, credentials or install hooks).

## Evaluated, not installed

| Skill | Why not |
|---|---|
| anthropics `mcp-builder` | Neither project builds an MCP server. Add via `skill-discovery` when one is planned. |
| vercel `deploy-to-vercel`, `vercel-cli-with-tokens`, `vercel-optimize` | Deploy/credential-handling; this project deploys on its own VPS and forbids deploys from agent sessions. |
| Code review, debugging, testing, security, simplify | Built-in `/code-review`, `/security-review`, `/simplify` and the `engineering:*` plugin skills already cover these; no replacements. |
| Third-party audio/video/image-quality skills | None from a first-party or high-trust source were found worth vetting; custom `cm-*` skills cover the gap and defer to existing code. |

## Maintenance

Validate: `for d in .claude/skills/*/; do python3 .claude/skills/skill-creator/scripts/quick_validate.py "$d"; done`.
Refresh a vendored skill by diffing upstream against the copy, reviewing, and
updating the commit column. Add new skills through `skill-discovery`.
