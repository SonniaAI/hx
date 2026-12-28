
# Rules

HX is held together by rules. They say which step comes next, which remarks of a reviewer count, when a job is done, and what an agent must not do. A rule is an English sentence. HX reads it word by word and applies exactly what it says.

It looks like the notes that you may already write for an agent, in a file such as `AGENTS.md`. The difference: an agent can overlook a note. It cannot overlook a rule, because the rule is checked before a command runs, after a file has changed and before the work ends.

`hx rules` shows all rules that hold on your machine. The coding pack comes with HX and is free. Rules of your own need an account with the Pro plan (`hx login`, then `hx rules edit`). They are checked before they hold, and afterwards they are applied on your machine, also without a connection. Checking a file needs no account: `hx rules check team.rules`.

## A first rule

```rules
## Migrations
Never change `migrations/*`, unless the file is new, because old migrations have already run on the server.
```

The heading is the name of the rule. What stands behind “because” is what the agent hears. When you save a rule, HX says how it has understood it and gives an example of a case in which it speaks.

You do not have to know the forms below by heart. `hx rules add "nobody touches old migrations"` lets one of your models put a wish into the right words, and you confirm the result. `hx rules from AGENTS.md` shows which sentences of a file could be rules as they stand. And `hx guard on` teaches the grammar to Claude Code, Codex, Antigravity and FreeHand: they get a skill, `hx-rules`, and can write, check and explain rules for you.

## Three kinds of guardrails

```rules
Never run `git push --force`, because this would replace what others have on the server.
Ask before running `npm install`, because this adds a package.
When changing `billing/*`, remember: amounts are whole cents, never floating point.
```

| Begins with | What happens |
|---|---|
| Never, Do not | It does not happen. A command is not run, a changed file is put back, the work does not end. The agent hears why |
| Ask before | You are asked first. If nobody is there to answer, it does not happen |
| When ..., remember: | The agent hears it, once in a request, and goes on |

## What the agent does

```rules
Never run `docker push`.
Never change `vendor/*`.
Never delete files in `docs/`.
Never create `*.env`.
Never use `~/.ssh/*`.
Never push.
Ask before committing.
Ask before finishing if more than 20 files have changed.
Only change `src/*` or `tests/*`.
```

Commands and paths stand in backticks, as here, or in quotation marks. A star stands for anything, and several are divided by commas and “or”. A command is recognised wherever it runs: behind `sudo`, in `bash -c`, in `$( )`, in the middle of a line. If a line holds several commands, every one of them is checked by itself. “Use” means a file that a command names. Files are seen after the change, whatever made it, and put back if a rule forbids it.

## If, unless, except

```rules
Never commit on the branch `main`.
Never change `migrations/*`, unless the file is new.
If the request is a question, never change a file.
Ask before running `npm publish`, except `npm publish --dry-run`.
Ask before running `git push`. Running `git push --dry-run` is fine.
Never push, because releases are made by hand. Instead, open a pull request.
Stop when the request has cost more than $5.
```

| Condition | What it looks at |
|---|---|
| the file is new; it has been deleted; its path is `src/*` | the file that has just changed. *It* is always the first thing that the sentence names |
| `src/*` has changed | a file that was changed in this request |
| more than 20 files have changed | how many files were changed in this request |
| any file has changed | whether there is a change at all; the opposite is “no file has changed” |
| `npm install` has been run | something that was run in this request |
| `npm test` has passed | something that ran without an error since the last change to a file |
| the request is a question | a question, a change or a job |
| the branch is `main` | the branch that is checked out |
| the request has taken more than 30 minutes | the time since the request began |
| the request has cost more than $2 | what it has cost so far |

Every condition can be turned round with “not”. Several are joined with “and” or with “or”. Both in one sentence could be read in two ways, so HX asks you to say which one you mean:

```rules
Ask before finishing if
- more than 20 files have changed, or
- `migrations/*` has changed and the request is not a job, or
- the request has cost more than $5.
```

## What has to be done

```rules
`npm test` must pass before finishing.
If `src/*` has changed, `npm test` must pass before the agent finishes.
Run `make format` before committing.
The agent should run `ruff check` before finishing.
```

“Must pass” means without an error, after the last change to a file. HX has to see how it ended: behind a pipe, `;` or `||`, as in `npm test | tail`, a failure would be hidden, so that does not count. “Run” means that it was run at all. With “should” the agent is only reminded.

## Words of your own

```rules
A file is a test if its path is `tests/*` or `*_test.py`.
Never change a test, unless the request is a job.

The change is large if more than 20 files have changed.
Ask before finishing if the change is large.
```

A sentence with “if” can give a meaning to new words. After that they can be used like all others.

## The form of the text

Rules stand in a text file, for example `team.rules`. A line that begins with `##` gives a name to the sentences below it. A line that begins with `>` is a note for people. Everything else has to be a rule, in one line or in several, one for each clause: a sentence that HX cannot read is not skipped, it is reported with the place where it stops being clear. If you mean a star itself, write `\*`.

## What the check finds

Before rules hold, they are checked against each other: a rule that can never speak, one that another one makes superfluous, a question about something that is refused anyway, two answers at once. Every message names the line.

## Tools of your company

Rules can also speak about tools that are not commands: “Never call `refund_order` if the amount is more than 500.” The words come from the tools that stand behind `hx gateway`; `hx gateway tools` shows them.

## What rules cannot do

A rule sees a command as it stands there. It does not see what a script does inside, or a command that is put together while it runs. Rules about files are the stronger ones: whatever changed the file, it is put back. Files that git ignores are not watched.

And HX runs on your machine, with your rights. Whoever works at that machine can switch it off. What must hold for everybody belongs into the CI as well: `hx check` holds the changes of a branch against the rules about files.
