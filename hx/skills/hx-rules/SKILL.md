---
name: hx-rules
description: Writes, checks and explains rules for HX, the guardrails that coding agents have to keep. Use it when the user wants a rule for agents ("nobody touches old migrations", "the tests have to pass first"), wants to turn AGENTS.md, CLAUDE.md, a policy or a habit into rules, or asks what a rule does. Also for files that end in .rules.
---

# Rules for HX

A rule is an English sentence with a fixed grammar. HX compiles it and enforces it before a command runs, after a file has changed and before the work ends. Only the forms on this page exist. A sentence that sounds right but is not built like these is a mistake, and HX says so.

## How to work

1. Sort what the user wants: what must never happen, what needs a question, what is only advice. Look into the project for the real names of folders and commands. Never invent a path or a command.
2. Write the rules into a file such as `team.rules`, with the forms below. One wish may need two sentences, and one sentence is better than two.
3. Check it: `hx rules check team.rules`. It needs no account. It names the place of every mistake, says back how each sentence was understood, and gives a case in which it speaks. Repair and check again until no line says `mistake`.
4. Compare what HX says back with what the user wanted. A sentence can be correct and mean something else.
5. Show the user the rules and what could not be said. Only after the user agrees: `hx rules push team.rules` puts them into force for his account (Pro). It replaces his earlier rules, so begin with `hx rules mine > team.rules` if there are any.

## The parts of a sentence

```rules
## Old migrations
Never change `migrations/*`,
  unless the file is new,
  because old migrations have already run on the server.
```

| Part | Here | Meaning |
|---|---|---|
| name | `## Old migrations` | a heading names the sentences below it |
| effect | Never | what HX does |
| action | change | what the agent does |
| object | `migrations/*` | on what: a pattern in backticks, `*` stands for anything |
| condition | unless the file is new | when it holds, or when it does not |
| reason | because ... | what the agent is told. Give one whenever you can |

A line that begins with `>` is a note for people. A sentence ends with a full stop. Put each clause on a line of its own and indent every line after the first by two spaces.

## Five effects

```rules
Never run `git push --force` or `git push -f`,
  because this would replace what others have.
Ask before running `npm install`,
  because this adds a package.
When changing `billing/*`,
  remember: amounts are whole cents, never floating point.
Only change `src/*` or `tests/*`.
Run `pnpm *` instead of `npm *`,
  if `pnpm-lock.yaml` exists.
```

`Never` refuses: the command does not run, the file is put back, the work does not end. `Ask before` asks the user each time. `When ..., remember:` only tells the agent. `Only` refuses everything else. `Run ... instead of ...` exchanges the command before it runs and tells the agent: prefer it to `Never` whenever the text names the command to use. The `*` stands behind both commands and carries over what follows; without it only the exact command is exchanged.

## What an agent does

| Action | Example |
|---|---|
| run a command | Never run `docker push`. |
| change, create or delete files | Never delete `docs/*`. Never create `*.env`. |
| use, that is name a file in a command | Never use `~/.ssh/*`. |
| push, commit | Never push. Ask before committing. |
| finish | Ask before finishing if more than 20 files have changed. |

A pattern for a command covers the command with more words behind it: `git push` also means `git push origin main`. It does not know other spellings, so name the short form of an option as well: Never run `git push --force` or `git push -f`. Several objects are divided by commas and `or`: Never run `npm publish`, `yarn publish` or `pnpm publish`.

## Conditions

Put them behind `if`, `unless` or `when`, or at the beginning: If the request is a question, never change a file.

| Condition | |
|---|---|
| the file is new | made in this conversation and not committed yet |
| the file has been deleted, its path is `src/*` | the file that was just changed |
| the file is written by `make gen`, also short: except with `make gen` | for generated files: Never change `*.pb.go`, except with `make generate`. |
| `src/*` has changed, any file has changed, no file has changed | in this request |
| more than 20 files have changed | also: fewer than, at least, at most |
| `npm test` has passed | ended without an error after the last change |
| `make format` has been run | at all, in this request |
| the request is a question, a change, an operation, a job | one of the four |
| the request contains `migration` | the user's own words: Never change `migrations/*`, unless the request contains `migration`. |
| the branch is `main` | also short: Never commit on the branch `main`. |
| the project is `acme/shop` | the repository on the Git remote, or the folder's name: for a rule that is meant for one project only |
| `pnpm-lock.yaml` exists | a file or folder of the project, now |
| `uv` is installed, `uv` is not installed | a program on this machine |
| the request has cost more than $5, has taken more than 30 minutes | so far |

Turn one round with `not`: the request is not a job. Join several with `and`, or several with `or`, but never both in one line. For both write a list:

```rules
Ask before finishing if
- more than 20 files have changed, or
- `migrations/*` has changed and the request is not a job.
```

Single exceptions: Ask before running `npm publish`, except `npm publish --dry-run`. Another way out: Never push, because releases are made by hand. Instead, open a pull request.

## What has to be done first

```rules
If `src/*` has changed,
  `npm test` must pass before the agent finishes.
Run `make format` before committing.
The agent should run `ruff check` before finishing.
Stop when the request has cost more than $5.
```

`must pass` needs a run without an error after the last change. `Run ... before` needs any run. `should` only reminds.

## Words of your own

```rules
A file is a test
  if its path is `tests/*` or `*_test.py`.
Never change a test,
  unless the request is a job.
```

## Usual mistakes

| Wrong | Right |
|---|---|
| Avoid editing old migrations. | Never change `migrations/*`, unless the file is new. |
| Make sure that tests pass. | `npm test` must pass before finishing. |
| Never edit files in the vendor folder. | Never change `vendor/*`. |
| Never push to main. | Never push on the branch `main`. |
| Ask before deleting anything important. | Name it: Ask before deleting `data/*`. |
| Write clean code. | Not a rule. It stays advice in AGENTS.md. |
| Never commit if tests failed and files changed or it is late. | One of `and` and `or`, or a list. |

## What a rule cannot see

It sees commands, files, the branch, the kind of the request, its cost and its time. It cannot judge quality, style or intent, does not know the clock or the day, and does not see what a script does inside. Say so instead of writing a rule that only looks like it.
