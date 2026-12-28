# HX

**A coding agent that lets a small model do the work, with rules you can read deciding around it.** HX runs on your machine, with the models you already have: your ChatGPT plan, Claude Code, Antigravity, Muse Code, or your own API keys.

[Website](https://hx.sonnia.ai) · [Rules](docs/rules.md) · [Gateway](docs/gateway.md) · [Models and sign-ins](docs/models.md) · [What leaves your machine](docs/privacy.md)

> Preview. The models run commands with your rights, and there is no sandbox. The safety rules below stop common mistakes, not a determined attacker. For code you do not trust, use a container or a virtual machine.

## Install

macOS and Linux (Windows: in WSL). You need git.

```bash
curl -LsSf https://hx.sonnia.ai/install.sh | sh
```

Or with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install --python 3.12 git+https://github.com/arthur-drozdov/sonnia-hx
```

If you use the editor Helix, its command is called `hx` as well. Then call this one `sonnia-hx`.

## First steps

```bash
curl -LsSf https://hx.sonnia.ai/install.sh | sh
cd your/project
hx
```

HX opens in your terminal. It takes the models that are signed in on your machine and says which; if there are none, it starts with a sign-in. Then write what you want: a question about the code, a change, or a job with a result that can be checked.

| In the conversation | |
|---|---|
| `/rules` | the rules that hold here, to read and to search |
| `/why` | what rules have decided, and because of which facts |
| `/model`, `/reviewer` | who does the work, and who reads it once (also nobody) |
| `/undo`, `/diff` | takes a change back, or shows it |
| `/all` | everything that was found out for an answer, not only the short one |
| `/good`, `/bad` | how it turned out. What you criticise goes along with every further request |
| Esc | stops everything. What was done stays, and "go on" takes it up again |
| `/help` | the rest: images, `@file`, themes, earlier conversations |

You can write while HX works: the model reads it before its next step. "Thanks" or "run it again with -v" is one short call and starts no review; a message that changes files gets one, however short it is.

```bash
hx "why does the import fail when the file is empty?"     # opens HX and begins with this
hx -c                                                     # goes on with the last conversation here
hx -p "--dry-run should also skip the upload step"        # one request without the screen, for scripts and pipes
hx help all                                               # every command and option
```

HX needs no account. Nothing is sent to us unless you connect one.

## What it does

1. **It finds out what you want.** A question about the code, a change to the project, or a job with a result that can be checked.
2. **The small model works,** in the way that fits. A question is shared by three runs: one explains, one collects names and values, one tries things out. A job only ends when a command proves every requirement.
3. **A strong model reads the result once.** Rules decide which of its remarks count, and the small model completes the work.
4. **Rules watch every command.** Force pushes and deleting your home folder are refused. Pushing, publishing, deploying and throwing away uncommitted work ask you first.

Which step comes next, which remark counts and when a job is done is never left to a model. It is written in [rules](docs/rules.md). A rule is an English sentence that HX reads word by word and applies exactly as it stands:

> **Pushing**<br>
> Ask before running `git push`, because this sends commits to a server. Running `git push --dry-run` is fine.

`/rules` shows all of them, and one line in the conversation says so whenever a rule decides something. `hx rules from AGENTS.md` shows which sentences of a file that you already have could be rules.

## How well it works

We measured the small model alone and with HX on tasks that nobody had tuned HX for:

| Test | Small model alone | With HX |
|---|---:|---:|
| 65 questions about codebases, every point answered | 42.9% | **63.1%** |
| 197 changes to real projects, could be merged as they were | 13.2% | **37.8%** |
| 20 hard tasks in a terminal | 23.8% | **42.5%** |

So look at every change before you merge it. These are our own tests and no official scores. The small model was GPT-6.1 Terra, GPT-6.2 Sol (low) or Muse Ember 1.1, the reviewer Claude Opus 5.6. They were made with the loop that HX used before it ran in FreeHand. On 58 practice changes the small model did at least as well in FreeHand: 79% passed their tests instead of 74%. More on [hx.sonnia.ai](https://hx.sonnia.ai).

Do not take our word for it. `hx trial` lets the small model alone and HX make past changes of your own project once more, and the tests that came with these changes decide. [How that works](docs/trial.md)

## The same rules in your other agents

```bash
hx guard on             # FreeHand, Claude Code, Codex and Antigravity ask HX before a command runs or a file is changed
hx guard off
```

In Claude Code and Codex this includes the end of the work, for example "`npm test` must pass before finishing". Codex runs new hooks only once you trust them: type `/hooks` there.

These agents also get a [skill](hx/skills/hx-rules/SKILL.md) that teaches them the grammar of the rules. Ask one of them: "Turn the conventions in our AGENTS.md into HX rules." `hx rules check team.rules` checks any file of rules, without an account.

## Guardrails for your company's tools

An agent that refunds orders or sends e-mails works with tools that speak MCP. `hx gateway` stands in front of them and holds every call to your rules:

> Never call `refund_order` if the amount is more than 500, because larger refunds need a person.

```bash
hx gateway add shop -- npx shop-mcp
hx gateway tools        # what rules can say about each tool
hx gateway on
```

More in [Guardrails in front of your company's tools](docs/gateway.md). Rules of your own need an account.

## With an account

The agent, the coding rules and the safety rules are free and stay on your machine. An account at [hx.sonnia.ai](https://hx.sonnia.ai) adds an overview of all your machines. With the Pro plan come rules of your own (`hx rules add "never touch old migrations"`), rules learned from what became of earlier changes, and your rules in the CI (`hx check`) and in front of [tools that your agents use](docs/gateway.md). Rules and records for a whole company are part of Enterprise.

## Built on FreeHand

HX runs its models in [FreeHand](https://github.com/microsoft/FreeHand) by Microsoft, an agent harness that leaves every decision to the model, and its screen is FreeHand's as well. That is right for frontier models; its authors write that smaller models do better in other harnesses. HX is the other half: the decisions that a small model gets wrong are made by rules. You can open every session of HX in FreeHand and go on there. HX is not affiliated with Microsoft.

## Development

```bash
git clone https://github.com/arthur-drozdov/sonnia-hx && cd sonnia-hx
uv venv && uv pip install -e .
cd tests && ../.venv/bin/python -m unittest
```

Apache License 2.0. Questions and reports: [issues](https://github.com/arthur-drozdov/sonnia-hx/issues), or sonnia@sonnia.ai for anything about security.
