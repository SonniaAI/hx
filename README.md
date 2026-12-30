# HX

**A coding agent for the terminal in which your model does the work and HX checks it against rules you can read.** HX runs on your machine with the models you already have access to: a ChatGPT plan, Claude Code, Antigravity, Muse Code, or your own API keys.

[Website](https://hx.sonnia.ai) · [Rules](https://github.com/SonniaAI/hx/blob/main/docs/rules.md) · [Gateway](https://github.com/SonniaAI/hx/blob/main/docs/gateway.md) · [Models and sign-in](https://github.com/SonniaAI/hx/blob/main/docs/models.md) · [Privacy](https://github.com/SonniaAI/hx/blob/main/docs/privacy.md)

> Preview. The models execute commands with your user's permissions and without a sandbox. The safety rules below prevent common mistakes, not a determined attacker. Run HX in a container or a virtual machine when you work on code that you do not trust.

## Installation

macOS and Linux (on Windows, inside WSL). Git and Bash are required. Install the [PyPI release](https://pypi.org/project/sonnia-hx/) with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install sonnia-hx
```

Or, if you don't have uv, use the installer:

```bash
curl -LsSf https://hx.sonnia.ai/install.sh | sh
```

Start HX with `hx`. If you also use the Helix editor, use the installer above and start the agent as `sonnia-hx`.

- **Update:** `uv tool upgrade sonnia-hx`. If you previously installed our GitHub tool named `hx`, uninstall that tool first with `uv tool uninstall hx`. This keeps your settings and project history.
- **Virtual environment:** `python -m pip install sonnia-hx` (Python 3.10 or later).
- **Latest GitHub revision:** `uv tool install --python 3.12 git+https://github.com/SonniaAI/hx`.

## First steps

```bash
cd your/project
hx
```

On first launch you choose a working model and a strong reviewer, or select **No reviewer**. The reviewer has to be at least as strong as GPT-6.2 Sol (medium). We recommend GPT-6.3 Astra (medium) or stronger. Each uses your own subscription or API key. HX remembers your choices. Change them with `/model` and `/reviewer`, or give one kind of request [a model of its own](https://github.com/SonniaAI/hx/blob/main/docs/models.md#give-a-kind-of-request-its-own-model). Then describe what you need: a question about the codebase, a change, a single operation or a job whose result can be verified by a command.

| Command in a conversation | Effect |
|---|---|
| `/rules` | list and search the rules in force; `/rules add` creates one |
| `/why` | list the decisions that rules made and the facts they were based on |
| `/model`, `/reviewer` | select the working model and the reviewer, or disable the review |
| `/diff`, `/undo` | show or revert changes to project files |
| `/review` | have the reviewer read an edit that the rules considered too small for a review, or ask again if the reviewer did not answer |
| `/all` | show the complete findings behind a condensed answer |
| `/good`, `/bad` | rate the result; the criticism is added to the context of later requests in this project |
| `/privacy` | show the sharing state and the last trace, change the setting, delete what was sent |
| Esc | interrupt; completed work is kept and "go on" resumes it |
| `/help` | everything else, including images, `@file` references, themes and earlier conversations |

**Undo only restores project files.** If `config.ini` links to a file outside the project, `/undo` can restore the link, not the settings in that file. Back up the settings separately. HX warns you when it sees a change through a link named in a command. It can miss changes inside scripts or tools, so don’t rely on a warning.

For a codebase question, HX restores temporary edits it can attribute to commands, even if you interrupt the investigation. If it cannot tell who changed a file, it leaves it alone and tells you. Check the files before you resume. [What can be restored](https://github.com/SonniaAI/hx/blob/main/docs/rules.md#protect-your-work).

You can type while HX is working; the model reads the message before its next step. HX keeps edits you save between commands and while a request is stopped. [File rules](https://github.com/SonniaAI/hx/blob/main/docs/rules.md) explain what happens if you save during a command. Short errands such as "run it again with -v" take a single model call and no review. HX condenses a long conversation when the context window is nearly full; `/compact` does it earlier.

```bash
hx "why does the import fail when the file is empty?"     # open a conversation with this request
hx -c                                                     # continue the last conversation in this folder
hx -p "--dry-run should also skip the upload step"        # one request without the interface, for scripts and pipes
hx help all                                               # complete command reference
```

In scripts, `hx -p` exits with 0 when the work is done and nothing is open. It exits with 1 when something is: a requirement without proof, a review that did not take place, or accepted findings for which no time was left. The work stays in the folder either way. `hx -p --resume` asks for the missing review again or continues with the open findings.

## How it works

1. **Classification.** HX determines whether the request is a question about the code, a change to the project, an operation that a command or two settle, or a job with a verifiable result.
2. **Execution by the small model.** The strategy depends on the class. A question that needs nothing from your project, such as "what does EINTR mean?", goes to the reviewer, which gives one reply and says if it is unsure. A question that one place in the code settles takes a single run that checks its answer once. A question that needs investigation is split across three runs: one explains, one collects names and values, one tests hypotheses by executing code. An operation, such as "run the migration" or "commit this", is carried out once. For a job, HX runs checks and shows which requirements remain unproven. Consecutive requirements that use the same command share one run, with each expected result checked separately.
3. **One review by a strong model.** Rules decide which of the reviewer's findings count, and the small model resolves those. A short edit that the request spells out skips the review; a search then looks for the replaced names, lines and phrases elsewhere in the project, and the small model changes those places too or names them to you. In a small change, a finding that goes beyond your request is reported and not carried out. `/review` asks for a skipped or missing review. If the reviewer cannot be reached or its reply cannot be read, HX says so and names the reason. It never reports a missing review as one without findings.
4. **Rules on every command.** Force pushes and the deletion of your home folder are refused. Pushing, publishing, deploying and discarding uncommitted work require your confirmation. HX asks before a Git commit unless you clearly requested it. “Don’t commit” stops the command. If a program such as `rg` is missing on your machine, HX runs the search with one that is there and says so.

No model decides which step comes next, which finding counts or when a job is complete. These decisions are [rules](https://github.com/SonniaAI/hx/blob/main/docs/rules.md): English sentences with a fixed grammar, which a parser compiles and HX evaluates deterministically.

```
## Pushing
Ask before running `git push`,
  because this publishes commits to a remote repository.
Running `git push --dry-run` or `git push -n` is fine.
```

`/rules` lists all of them, and the conversation shows a line whenever a rule intervenes. When you state a standing preference in a request, for example "from now on use pnpm", HX offers to keep it as a rule after it has answered.

## Evaluation

We compared the small model alone with the same model inside HX on held-out tasks, which were not used to tune HX:

| Test | Small model alone | With HX |
|---|---:|---:|
| 65 questions about codebases, every point answered | 42.9% | **63.1%** |
| 197 changes to real projects, mergeable without edits | 13.2% | **37.8%** |
| 40 hard terminal tasks | 51.3% | 54.4%, within chance |

These are our own measurements with the research version of HX. The small models were GPT-6.1 Terra, GPT-6.2 Sol (low) and Muse Ember 1.1, the reviewer was Claude Opus 5.6. The method and further results are on [hx.sonnia.ai](https://hx.sonnia.ai).

`hx trial` runs the same comparison on your repository: the small model alone and HX reimplement past commits. The tests from those commits decide whether an attempt works, and a strong model that did not take part checks whether it is complete enough to merge. See [Trial](https://github.com/SonniaAI/hx/blob/main/docs/trial.md).

## Rules for MCP tools

Agents that issue refunds or send e-mail act through tools that speak MCP, the Model Context Protocol. `hx gateway` is a proxy in front of those servers that evaluates your rules on every call:

```
Never call `refund_order`
  if the amount is more than 500,
  because larger refunds need a person.
```

```bash
hx gateway add shop -- npx shop-mcp
hx gateway tools        # the terms that rules can use for each tool
hx gateway on
```

See [Gateway](https://github.com/SonniaAI/hx/blob/main/docs/gateway.md). Rules of your own require the Pro plan.

## Accounts and plans

The agent, the coding rules and the safety rules are free, run locally and need no account. An account at [hx.sonnia.ai](https://hx.sonnia.ai) adds an optional activity overview across your machines. The Pro plan adds your own rules (`hx rules add "never touch old migrations"`), rules proposed from the outcome of earlier changes, enforcement in CI (`hx check`) and enforcement in front of [MCP tools](https://github.com/SonniaAI/hx/blob/main/docs/gateway.md). Rules and audit records for an organisation are part of the Enterprise plan, for which trace sharing is off.

## Development

```bash
git clone https://github.com/SonniaAI/hx && cd hx
uv venv && uv pip install -e .
cd tests && ../.venv/bin/python -m unittest
```

Apache License 2.0. Report bugs in the [issue tracker](https://github.com/SonniaAI/hx/issues) and security problems to sonnia@sonnia.ai.
