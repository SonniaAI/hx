# Hooks for other agents

`hx hooks on` enforces your rules in Claude Code, Codex and Antigravity as well. It is meant for teams in which not everybody works with HX, and for machines on which several agents are in use.

```bash
hx hooks on             # every supported agent that is installed on this machine
hx hooks on claude      # one of them: claude, codex, antigravity
hx hooks status
hx hooks off
```

The command registers HX as a hook in the settings of the agent. The agent then starts `hx hook NAME` before it runs a shell command or writes a file, passes the event as JSON on standard input and obeys the decision. The safety pack and the rules of your account are evaluated there exactly as in HX, on your machine and without a model.

| Agent | Settings file | Before a command | Before a file is written | Before the agent finishes | `Ask before` rules |
|---|---|---|---|---|---|
| Claude Code | `~/.claude/settings.json` | yes | yes | yes | asks you in Claude Code |
| Codex | `~/.codex/hooks.json` | yes | yes | yes | refuses, because Codex hooks cannot ask |
| Antigravity | `~/.gemini/config/hooks.json` | yes | yes | no | asks you in Antigravity |

- Codex runs new hooks only after you have trusted them: start `codex`, enter `/hooks` and trust the entries of HX.
- The rest of the settings file is preserved. The previous version is saved beside it with the suffix `.before-hx`.
- If the hook itself fails, the command is refused and the error is reported, so a broken installation cannot disable a rule without notice.
- Decisions are appended to a log below `~/.hx`. Work done in other agents produces no traces: [Privacy](privacy.md).
