<!-- agent-skill-stack:start -->
## Engineering routing

- One lifecycle owner per phase. Never run two workflows over the same code.
- Compound Engineering (`ce-*`) is the default owner: planning, implementation, debugging, review, PR/CI, shipping, learning. The one exception is starting a whole new endeavor larger than one session: suggest `/wayfinder`. Its bundle (grilling, domain-modeling, to-spec, to-tickets and the rest) runs only when typed, delegated by name, or explicitly asked for.
- Methodology, frontend, security, and infrastructure skills augment that owner; they do not replace it.
- A reference or knowledge skill firing is not a phase being owned. If one is the only skill that fired on non-trivial work, an owner is still missing.
- For non-trivial engineering work, consult the `engineering-router` skill first. Trivial edits need no orchestration.

## Sandbox runs

- Agents and subagents launched for unattended sandbox work, and the subagents they start, run on Opus at most. Never give them a stronger model than Opus, even when the launching session runs on one.
- Never run a host `/login` while an agent sandbox is running. It revokes the token the agent inside is using.
<!-- agent-skill-stack:end -->
