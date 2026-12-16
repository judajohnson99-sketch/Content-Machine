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
| Third-party / video | Vendored verbatim on the owner's explicit override of the vetting policy (2026-12-16); see Provenance for what each one does | `lemo-opuscar`, `pixelfx`, `video-shotcraft` |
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
| lemo-opuscar | lemomo-ai/lemo-opuscar `plugin/skills/lemo-opuscar` | 439b98a | Markdown CC BY-NC 4.0 (non-commercial); `LICENSE` and `LICENSES/` texts included | none. Policy override by owner: `scripts/setup.sh` clones/updates the library into `~/lemo-opuscar` and installs Node/Python packages at runtime; instructions are fetched from that library |
| pixelfx | patch-gg/pixelfx `skills/pixelfx` | 5294518 | MIT (`LICENSE` included) | none. Policy override by owner: tells the agent to `git clone` pixelfx at use time, and its publish section installs `pch` via `npm i -g` or `curl \| sh` and posts publicly to patch.gg |
| video-shotcraft | Vincentwei1021/video-shotcraft (whole repo, `.git` excluded) | 16e66b0 | Apache-2.0; BGM under Mixkit licence per `assets/audio/ATTRIBUTION.md` (`bgm-tech-house.mp3` source unverified) | none. Policy override by owner: 57 MB, `npm install` Remotion template, Freesound download scripts, `publish/upload_post.py` needs `UPLOAD_POST_API_KEY`; keeps one relative in-skill symlink `workbench/demosrc -> ../demos` |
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
