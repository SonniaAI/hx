# Using rules

Use `/rules` in a conversation to see the rules HX follows. If HX stops a command or asks for approval, type `/why` to see which rule applied and why.

The built-in rules are free. With Pro you can add your own, for example to protect old migrations or require a passing test before HX finishes.

## When HX asks before a commit

With the default safety rules, “Commit this” lets HX try `git commit` once. “Review the last commit” does not give permission. If the request is unclear, conditional, or limited to certain files, HX asks you first. Without someone there to answer, the command does not run.

“Don’t commit” stops the command for that request, even if you previously allowed commits. To change your mind, start a new request. Creating a repository does not give HX permission to commit. Pushing, amending history and skipping Git checks still have their own approvals.

HX recognizes common instructions in English. It checks commands it can see, not what a script might do internally. If you want to approve every commit, you can add a rule:

```rules
## Ask me first
Ask before committing.
```

## Add a rule

Describe what you want in a conversation, or run this in your project:

```sh
hx login
hx rules add "Never edit a migration that already exists"
```

HX shows you a draft. Check the folder, the exception and the example before you confirm. For a project that keeps migrations in `migrations/`, the rule could look like this:

```rules
## Migrations
Never change `migrations/*`,
  unless the file is new,
  because old migrations have already run on the server.
```

HX can create a new migration, but it restores an existing one if a command changes it. The reason after `because` helps the model choose another approach.

**Check the scope.** Personal rules apply across projects on your connected machines. Use a specific path and check the rule in another project before relying on it.

## Choose what HX should do

**Block an action.** HX refuses the command and gives the reason.

```rules
Never run `git push --force`,
  because this would replace what others have on the server.
```

**Ask first.** You can approve or decline. If HX cannot ask, it refuses the action.

```rules
Ask before running `npm install`,
  because this adds a package.
```

**Run another command instead.** HX exchanges the command before it runs and tells the model, so no time is lost on a second attempt.

```rules
Run `pnpm *` instead of `npm *`,
  if `pnpm-lock.yaml` exists,
  because this project uses pnpm.
```

The `*` is whatever follows the command: `npm install lodash` becomes `pnpm install lodash`. Without a `*`, HX exchanges only that exact command. The new command still has to pass your other rules. If HX cannot exchange it safely, for example inside quotes for another shell, it refuses the command and names the one to use. In Claude Code, your own permissions apply to the new command. Other coding agents are told which command to run.

HX does this by itself for some programs that are missing on your machine. If you do not have `rg`, a search runs with `git grep` or `grep`. `python` runs as `python3` if that is the name on your system. `/rules` shows the full list under “Machine”.

**Give a reminder.** HX passes this note to the model once per request. A reminder does not block the work.

```rules
When changing `billing/*`,
  remember: amounts are whole cents, never floating point.
```

**Require a check.** If HX changes the code again after the tests pass, it must run them again.

```rules
If `src/*` has changed,
  `npm test` must pass before the agent finishes.
```

Use `must pass` when the result matters. Run the test on its own: piping the output to another command can hide a failure. To require a step without checking its result, use `Run`:

```rules
Run `make format` before committing.
```

**Protect generated files.** Name the command that writes them, so the generator still works and only edits by hand are undone.

```rules
Never change `src/api/gen/*`,
  except with `make gen`,
  because these files are generated.
```

## Narrow a rule

Put paths and commands in backticks. Use `*` for a pattern, `if` for a condition and `unless` or `except` for an exception.

```rules
Never commit on the branch `main`.

Ask before running `npm publish`,
  except `npm publish --dry-run`.
```

| Condition | What HX checks |
|---|---|
| the file is new | HX created it in this conversation, and it is not committed yet |
| the file has been deleted; its path is `src/*` | The file that just changed |
| `src/*` has changed | Changes in this request |
| more than 20 files have changed | Number of files changed |
| any file has changed | Whether anything changed |
| `npm install` has been run | Commands run during this request |
| `npm test` has passed | Successful run after the last edit |
| the request is a question | Question, change, operation or job |
| the request contains `migration` | Your request, including follow-ups during the work |
| the branch is `main` | Current Git branch |
| the project is `acme/shop` | Owner and name from the Git remote `origin`, or the folder's name |
| `pnpm-lock.yaml` exists | A file or folder in your project |
| `uv` is installed; `uv` is not installed | Programs on this machine |
| the request has taken more than 30 minutes | Elapsed time |
| the request has cost more than $2 | Estimated model cost so far |

If several conditions apply, put each alternative on its own line:

```rules
Ask before finishing if
- more than 20 files have changed, or
- `migrations/*` has changed and the request is not a job, or
- the request has cost more than $5.
```

## Edit and check rules

- `hx rules edit` opens your rules in your editor. Use `##` for a name and `>` for a comment. HX flags unclear wording and conflicting rules before you save.
- `hx rules check team.rules` checks a file without saving it. You do not need an account. The rule text goes to Sonnia for checking. Saved rules run locally.
- `hx rules from AGENTS.md` finds instructions HX already recognises as rules.
- `hx check` checks a branch against file rules. See [continuous integration](https://hx.sonnia.ai/docs/#ci).
- To check actions such as refunds, see [Rules for MCP tools](gateway.md).

## Protect your work

HX restores a protected file to its state just before the command. Edits you save between commands, including while HX waits for approval, are preserved.

For a codebase question, HX also puts back temporary project edits when the investigation ends, even after cancellation or a model error. It needs to see when the commands start and finish. If it cannot tell who made a change, it leaves the file alone and tells you. If a command has not stopped, check the project before you continue. In a conversation, `/undo` skips the question without changing files. In a script, `hx --undo` targets the last recorded change, which may be from an earlier request.

**Wait until all commands finish before saving your own work.** HX cannot distinguish your save from the command's writes while it runs. If HX restores the file, it tells you where to find the copy in the request's `put-back` folder.

Command rules check the commands HX can see, not everything inside a script. File checks do not cover Git-ignored files or work that continues in the background after the command ends. Some [model tools](models.md) cannot ask for approval in advance. Rules are not a sandbox.

## Check a job's result

HX shows a checklist for longer jobs. Consecutive checks that use the same command share a run, but each expected result must match. A refused or failed command, or a check whose changes HX had to undo, cannot count as a pass.

If the check expects `0 failed`, a summary like `38 passed, 0 failed` matches and `10 failed` does not. HX looks for literal text, ignoring case, without cutting words or numbers short. It cannot tell that `not ready` means the opposite of `ready`, infer the units you meant, or check a requirement missing from the list. Prefer a test that exits with an error on failure. Review the checklist against your original request.

If a check prints more than 400,000 bytes, HX checks only the end of the log and labels the checklist entry **output limit**. A result printed only at the beginning cannot count. Ask for a shorter test summary that keeps the real exit status.
