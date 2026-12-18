# Agent skills pack in `algochains-mcp-server`

Provenance: [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) v0.6.19 (MIT), installed verbatim by `algochains-hivemind/scripts/sync_agent_skills.py` (re-run with `--check` to verify every copy).

## Repo rules override the pack

Real data only: never invent or return synthetic/placeholder values as real data. Account protection guards and broker auth boundaries stay in force; skills never call broker tools, never weaken guards and never print secrets. The proofk contracts (`specs/proofk/lanes/`) state `account-protection` and `real-data-only`.

## What is installed here

| Path | Contents | Discovery |
|---|---|---|
| `.claude/skills/` | 26 skills |
| `.agents/skills/` | 26 skills |
| `.windsurf/skills/` | 26 skills |
| `.claude/agents/` | accessibility-auditor, code-reviewer, security-auditor, test-engineer, web-performance-auditor | Claude Code subagents |
| `.claude/commands/` | `/a11y`, `/build`, `/code-simplify`, `/constraints`, `/plan`, `/review`, `/ship`, `/spec`, `/test`, `/webperf` | Claude Code slash commands |
| `.commandcode/commands/` | `/a11y`, `/agent-plan`, `/agent-review`, `/build`, `/code-simplify`, `/constraints`, `/ship`, `/spec`, `/test`, `/webperf` | Command Code custom slash commands (also user-global `~/.commandcode/commands/`) |
| `docs/agent-skills/references/` | 8 checklists | pack-level references |
| `hooks/agent-skills/` | SDD cache + simplify-ignore + session-start scripts and docs | **not wired**; opt-in per hook docs, never edit `settings.json` automatically |
| `docs/agent-skills/manifest.json` | SHA-256 of every installed file | `sync_agent_skills.py --check` |

## Using it

- **Command Code / open Agent Skills hosts**: skills are discovered from `.agents/skills/` and `.claude/skills/`; invoke `/using-agent-skills` to route or a specific skill like `/spec-driven-development`, `/test-driven-development`, `/code-review-and-quality`.
- **Claude Code**: the 10 lifecycle commands are `/spec`, `/plan`, `/build`, `/test`, `/constraints`, `/review`, `/webperf`, `/a11y`, `/code-simplify`, `/ship`; the 5 personas are subagents (accessibility-auditor, code-reviewer, security-auditor, test-engineer, web-performance-auditor).
- **Adoption is the pack's brownfield path** (verification-first, incremental): start with `context-engineering`, `code-review-and-quality`, `debugging-and-error-recovery`, `doubt-driven-development`; add `test-driven-development` where change is planned; then phase in the rest as new work runs `/spec -> /plan -> /build -> /review -> /ship`. Upstream adoption guide: `algochains-hivemind/docs/agent-skills/upstream/adoption-guide.md`.

## The 26 skills

- `accessibility-engineering`
- `api-and-interface-design`
- `browser-testing-with-devtools`
- `ci-cd-and-automation`
- `code-review-and-quality`
- `code-simplification`
- `constraint-driven-development`
- `context-engineering`
- `debugging-and-error-recovery`
- `deprecation-and-migration`
- `documentation-and-adrs`
- `doubt-driven-development`
- `frontend-ui-engineering`
- `git-workflow-and-versioning`
- `idea-refine`
- `incremental-implementation`
- `interview-me`
- `observability-and-instrumentation`
- `performance-optimization`
- `planning-and-task-breakdown`
- `security-and-hardening`
- `shipping-and-launch`
- `source-driven-development`
- `spec-driven-development`
- `test-driven-development`
- `using-agent-skills`

Pack checklists installed in `docs/agent-skills/references/`: `accessibility-checklist.md`, `agent-first-clis.md`, `definition-of-done.md`, `observability-checklist.md`, `orchestration-patterns.md`, `performance-checklist.md`, `security-checklist.md`, `testing-patterns.md`.

## Updating

```sh
python algochains-hivemind/scripts/sync_agent_skills.py --source <agent-skills checkout>
python algochains-hivemind/scripts/sync_agent_skills.py --check
```

A skill name must stay lowercase-hyphen and must match its directory (`SKILL.md` `name` = directory); the pack's own `scripts/validate-skills.js` is upstream's gate.
