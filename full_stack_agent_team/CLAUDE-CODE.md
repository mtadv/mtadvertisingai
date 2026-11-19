# Full-Stack Agent Team — Claude Code setup (user-level)

Installed as **user-level subagents** in `~/.claude/agents/` → available in every project on this machine, not just this one.

## The one command you need

```bash
cd /path/to/any/project
claude --agent cto
```

Your session IS the CTO. Talk to him directly ("Build me X", "What's risky about this", "Plan the MVP"). He delegates to his team via the Agent tool, verifies their output, and reports back with evidence. `@cto` appears in the startup header so you can confirm the agent is active.

Other agents are normally spawned by the CTO — you can also summon any one directly for a single task, e.g. `claude --agent security-engineer`, or just ask inside a normal session and Claude Code will delegate automatically based on their `description`.

## Path

- Agents: `~/.claude/agents/<name>.md` (20 files: cto, product-manager, business-analyst, solution-architect, technical-lead, ux-researcher, product-designer, design-system-designer, frontend-engineer, backend-engineer, mobile-engineer, data-engineer, api-integrations-engineer, qa-lead, test-automation-engineer, security-engineer, devops-sre, accessibility-specialist, technical-writer, release-manager)
- Format: YAML frontmatter (`name`, `description`, optional `color`) + role prompt. `tools` is deliberately omitted → agents inherit the default toolset, gated by your usual permission prompts.
- Editing: change any file and it applies to new sessions; the name in frontmatter is the identifier.

## Make the CTO the default for one specific project

Add to that project's `.claude/settings.json`:

```json
{ "agent": "cto" }
```

Then plain `claude` in that project runs as the CTO. (The `--agent` flag overrides the setting.)

## If you want agents that literally message each other (experimental)

Agent teams: set `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` in `~/.claude/settings.json` under `"env"`. With teams enabled, when the CTO spawns a *named* teammate, it launches as a teammate that can message other teammates directly, with a shared task list (Ctrl+T). You can also open any teammate with the arrow keys + Enter and talk to it directly.

Caveats (official, experimental): one team per session, no nested teams, lead is fixed, more tokens, no resume of in-process teammates. For most work, the stable `--agent cto` path is better: same delegation, fewer moving parts.

Useful limits/knobs (defaults are fine for most cases):
- Spawn depth: 3 layers below main conversation; `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` to change.
- Concurrency: 20 subagents at once; `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` to change.
- Pin a model per agent by adding `model: opus|sonnet|haiku` to its frontmatter.
- Give a role persistent cross-project memory by adding `memory: user` to its frontmatter.

## Suggested pilot

Don't unleash all 20 on your first task. Start with: CTO + product-manager + solution-architect + technical-lead + 1–2 engineers + qa-lead + security-engineer. Add design, data, mobile, integrations, devops and release specialists when the product actually needs them.

## Notes

- The original pack files (`00-cto.md` etc.) are unchanged; the installed versions adapt ARTEX-era references ("Main Agent" → you/CTO) and add a standard report contract.
- Inside any agent, consequential claims still require evidence from the session: commands run, tests passed, diffs reviewed. The CTO is instructed to verify before accepting.
