# Trial on your own repository

```bash
cd your/project
hx trial --list                         # list the commits that qualify; no model is called
hx trial                                # ten changes, the small model alone and HX
hx trial --with claude                  # additionally Claude Code with your settings
```

`hx trial` selects commits that changed both code and tests, and lets each arm of the trial implement the change again. The tests from the commit decide whether an attempt works, and a strong model, the examiner, checks whether it is complete. The report is written to `.hx/trial/trial.html` and `.hx/trial/trial.md`.

## Procedure

1. **Selection.** Candidates have 5 to 400 changed lines outside of tests and are spread over the history. HX runs their tests to verify that they fail before the change and pass with it.
2. **Estimate.** HX reports the number of runs and their expected cost and asks for confirmation.
3. **Requests.** The small model writes a request for each change from the commit. The requests are saved in `.hx/trial/requests.md`. Review and correct them, because a request that omits a requirement or reveals the solution distorts the comparison. Delete the text of a request to exclude that change.
4. **Requirements.** The examiner, a strong model, derives from each commit what a maintainer would insist on before merging, before it sees any result. The list is saved in `.hx/trial/requirements.md` and can be corrected in the same way.
5. **Execution.** Each arm works in a new folder outside your project that contains the files as they were before the change and a Git history with a single commit. Your later commits are not available there.
6. **Tests.** HX adds the tests of the change and runs them. A run that crashes is repeated once; if it crashes again it is reported as a crash, not as a failed attempt.
7. **Examination.** The examiner checks each result against the requirements without being told which arm produced it.

## Two measures

Tests show that the main case works. They rarely reveal an omission: the same defect in a second place, an unhandled error, a behaviour that was lost. The report therefore has two columns. **Tests passed** is the outcome of the tests. **Could be merged** requires that the tests pass and that every requirement is met. Unmet requirements are listed below each change.

- **Requirements state what has to hold, not how.** The examiner also checks the original commit against its own list. A requirement that the original does not meet, or that could not be foreseen from the request and the project, does not count. It stays in the file, marked `not met by the real commit:` or `not foreseeable:`; remove the mark to count it.
- **Changing a requirement** causes only that change to be examined again at the next `hx trial`. No run is repeated. If you delete all requirements under a heading, the change is excluded from this measure.
- **The examination is blind.** The examiner reads the request, the original change, the change of the arm with its surrounding code, and the list. It does not see the name, cost or duration of the arm. Lock files, generated files, tests and the folders of coding agents are removed. It reads each result twice, the second time with the requirements in reverse order; a third reading settles disagreements.
- **Choice of the examiner.** HX selects a strong model that is available on your machine and is not the reviewer. If there is none, the reviewer examines, and the plan and the report say so: HX is then judged by the model that helped it, which favours HX. `--examiner` selects a model for the whole trial, `--no-examiner` omits the examination.
- **It is the judgement of a model**, not of a maintainer. Lists can demand too much and verdicts can be wrong, so read a sample. The examiner's cost is reported separately and belongs to no arm, but it counts towards `--most-dollars`.

If the trial is interrupted, start `hx trial` again. It continues with the runs that are missing.

Trials send no traces to Sonnia, whatever your sharing setting is: [Privacy](privacy.md).

## Options

| Option | Effect |
|---|---|
| `--changes 10` | number of changes |
| `--since 2026-01-31` | only commits from this date on |
| `--test "npm test"` | the test command, if HX does not detect it. With pytest, jest, vitest, go and cargo, HX runs only the test files of the change; in other commands `{files}` is replaced with them |
| `--prepare "npm ci"` | command that prepares a new copy for its tests. By default `node_modules` and `.venv` are copied from your project |
| `--with claude`, `codex`, `strong` | an additional arm: Claude Code or Codex with your settings, or the reviewer of your setup alone. `claude/MODEL` selects a model. Can be repeated |
| `--most-dollars 10` | budget at list prices. No run starts if its expected cost exceeds the remainder; the last run can exceed the budget slightly |
| `--minutes 45` | time limit per run |
| `--examiner ENGINE/MODEL:EFFORT` | the model that examines whether a change is complete, for example `claude/claude-opus-5-6:medium` |
| `--no-examiner` | only the tests decide |
| `--again` | start a new trial and keep the previous one beside it |
| `--yes` | skip the confirmation |

## Interpreting the result

- Ten changes reveal a large difference, not a small one. The report states the confidence interval of each success rate.
- Neither passing tests nor the verdict of the examiner implies that you would merge the change. The changes are in `.hx/trial/runs`; read a sample of them.
- If your project is public, a model may have seen the finished change during training, or may download it. The report states this and lists every command that accessed the project's own repository or package.
- The models execute commands with your user's permissions and without a sandbox, as everywhere in HX. Trials run unattended, so an action for which a rule would ask is refused.
