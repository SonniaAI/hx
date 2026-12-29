# Rules

Rules make the control decisions in HX. They determine which step comes next, which of a reviewer's findings count, when a job is complete, and which actions an agent may not take. A rule is an English sentence with a fixed grammar. A parser compiles it into logic rules, and HX evaluates those deterministically; no model interprets a rule at run time.

Rules resemble the instructions that many projects keep for agents in a file such as `AGENTS.md`. The difference is enforcement: a model can ignore an instruction in its context, whereas HX evaluates a rule before a command runs, after a file has changed and before the work ends.

`hx rules` prints all rules in force. The coding pack is part of HX and free. Your own rules require the Pro plan (`hx login`, then `hx rules add` or `hx rules edit`). HX checks them before it saves them, and evaluates them locally, also when the machine is offline.

## A first rule

```rules
## Migrations
Never change `migrations/*`,
  unless the file is new,
  because old migrations have already run on the server.
```

The heading is the name of the rule. The text after "because" is the reason that the agent receives when the rule applies, so that it can choose another approach. When you save a rule, HX shows how the parser understood it and gives an example of a case in which it applies.

You do not need to know the grammar in advance:

- When you state a standing preference in a conversation, such as "never touch old migrations", HX offers to keep it as a rule after it has answered.
- `hx rules add "nobody touches old migrations"` has your working model translate the wish into the grammar. HX checks the result, returns errors to the model for one correction, and asks for your confirmation.
- `hx rules from AGENTS.md` lists the sentences of an existing file that already are valid rules.

## Three effects

```rules
Never run `git push --force`,
  because this would replace what others have on the server.

Ask before running `npm install`,
  because this adds a package.

When changing `billing/*`,
  remember: amounts are whole cents, never floating point.
```

| Form | Effect |
|---|---|
| Never, Do not | The action is refused: a command is not executed, a changed file is restored, the work does not end. The agent receives the reason |
| Ask before | HX asks you first. Without a terminal to ask at, the action is refused |
| When ..., remember: | The agent receives the text once per request and continues |

## Actions and objects

```rules
Never run `docker push`.
Never change `vendor/*`.
Never delete files in `docs/`.
Never create `*.env`.
Never use `~/.ssh/*`.
Never push.
Ask before committing.
Ask before finishing
  if more than 20 files have changed.
Only change `src/*` or `tests/*`.
```

Commands and paths are written in backticks or quotation marks. `*` matches any sequence of characters; write `\*` for a literal asterisk. Separate several patterns with commas and "or".

HX recognises a command wherever it is executed: after `sudo`, in `bash -c`, in `$( )` or in the middle of a line. If a line contains several commands, each is evaluated separately. "Use" refers to a file that a command names. File rules check the effects of a command, including writes made by a script. When a change is forbidden, HX restores the file to its state just before the command rather than to the start of the request. Saves made between commands, including while a command waits for your approval, stay in place.

**If you edit a protected file while a command is running**, HX cannot tell who wrote it. It enforces the rule and reports where it kept a copy of the overwritten file, in the request’s `put-back` folder. Wait until the command finishes to avoid a conflict. Overlapping tools share a snapshot until all of them finish. These checks are not a sandbox and do not cover ignored files or background programs after the command ends.

## Conditions and exceptions

```rules
Never commit on the branch `main`.

Never change `migrations/*`,
  unless the file is new.

If the request is a question,
  never change a file.

Ask before running `npm publish`,
  except `npm publish --dry-run`.

Ask before running `git push`.
Running `git push --dry-run` is fine.

Never push,
  because releases are made by hand.
Instead, open a pull request.

Stop when the request has cost more than $5.
```

| Condition | Evaluated against |
|---|---|
| the file is new; it has been deleted; its path is `src/*` | the file that has just changed. "It" always refers to the first object in the sentence |
| `src/*` has changed | the files changed in this request |
| more than 20 files have changed | the number of files changed in this request |
| any file has changed | whether there is a change at all; the negation is "no file has changed" |
| `npm install` has been run | the commands executed in this request |
| `npm test` has passed | a run with exit status 0 since the last change to a file |
| the request is a question | the class of the request: a question, a change, an operation or a job |
| the request contains `migration` | the text of the request, including what was added while the work was under way; upper and lower case are the same if the pattern is in lower case |
| the branch is `main` | the branch that is checked out |
| the request has taken more than 30 minutes | the time since the request began |
| the request has cost more than $2 | the cost of the request so far |

"Not" negates a condition. Conditions can be joined with "and" or with "or". A sentence that contains both would be ambiguous, so the parser rejects it; use a list instead:

```rules
Ask before finishing if
- more than 20 files have changed, or
- `migrations/*` has changed and the request is not a job, or
- the request has cost more than $5.
```

## Obligations

```rules
`npm test` must pass before finishing.

If `src/*` has changed,
  `npm test` must pass before the agent finishes.

Run `make format` before committing.

The agent should run `ruff check` before finishing.
```

"Must pass" requires exit status 0 after the last change to a file. HX must be able to observe that status: a pipe, `;` or `||`, as in `npm test | tail`, can hide a failure, so such a run does not count. "Run" requires only that the command was executed. With "should" the agent is reminded but not blocked.

## Definitions

```rules
A file is a test
  if its path is `tests/*` or `*_test.py`.
Never change a test,
  unless the request is a job.

The change is large
  if more than 20 files have changed.
Ask before finishing
  if the change is large.
```

A sentence with "if" can define a new term, which other rules can then use like a built-in one.

## File format

Rules are stored in a text file, for example `team.rules`. A line that begins with `##` names the rules below it. A line that begins with `>` is a comment. Everything else must be a rule, on one line or with one clause per line. The parser does not skip a sentence that it cannot read; it reports the line and the position of the error.

## Static checks

HX checks rules whenever it saves them. Besides syntax errors, a constraint solver detects rules that can never apply, rules that another rule makes redundant, questions about actions that are refused anyway, and contradictory effects. Every message names the line.

`hx rules check team.rules` runs the same checks without saving anything and needs no account. It returns exit status 1 on errors, so CI can validate a rule file that is kept in a repository.

## Rules for MCP tools

Rules can also refer to tools that agents call through `hx gateway`, including the arguments of a call. The available terms are derived from the schema of each tool; `hx gateway tools` lists them. See [Gateway](gateway.md).

## Limits

A command rule evaluates the command line. It does not see what a script does internally, nor a command that is assembled while it runs. File rules are the more reliable choice, because a forbidden change is reverted whatever caused it. Files that Git ignores are not watched.

HX runs on your machine with your user's permissions, and anybody who works on that machine can disable it. Enforce rules that must hold for a whole team in CI as well: `hx check` evaluates the file rules against the changes of a branch.

## When a command verifies a job

HX asks the working model for a list of requirements, checks and expected outputs. A single run of `pytest -q`, for example, can show both “12 passed” and “1 skipped”. When consecutive entries use the same command, HX runs it once and evaluates each expected output separately. The checklist names the shared check. A different command or a new submission starts a fresh check. A command the model ran earlier during its work is not reused as independent proof.

A refused command, a nonzero exit, a missing expected string or a check whose edits HX had to undo cannot establish success. If the list is malformed or longer than 15 entries, HX asks for a corrected list rather than accepting just part of it. An exit code and matching text establish only what the command actually tested; they cannot prove that the list covered everything you intended.
