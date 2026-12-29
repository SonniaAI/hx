# Try HX on your code

Compare HX with the same working model on its own. Both try to recreate past changes in separate copies of your project, starting from the code before each change. HX uses the original tests to check the results.

## Preview the changes

In a repository you trust, run:

```sh
hx trial --list
```

This lists commits that changed code and tests, without calling a model. Trials run commands with your permissions. Use an isolated environment for unfamiliar code.

## Run a comparison

```sh
hx trial --changes 10 --most-dollars 10
```

1. Check the estimated cost and confirm. HX uses your model accounts. The budget is based on list prices and the last run can take you slightly over it.
2. Review `.hx/trial/requests.md`. Add missing requirements and remove hints that give away the solution. Delete a request's text to leave it out.
3. Review `.hx/trial/requirements.md`. The examiner uses these criteria to judge completeness. Correct anything a maintainer would not reasonably expect.
4. Open `.hx/trial/trial.html` or `.hx/trial/trial.md`. If interrupted, run `hx trial` again to resume.

## Read the report

**Tests passed** means the change passed the original tests. **Could be merged** also requires a model to judge that every applicable requirement was met. The examiner does not see which approach produced a change. Check a sample in `.hx/trial/runs` yourself before deciding.

HX tries to use an examiner other than your reviewer. If the same model has to judge its own suggestions, the report says so. This can favour HX. The examiner's cost is reported separately and counts toward your budget.

With ten changes, small differences can be a matter of chance. Check the confidence intervals. If the project is public, the model might already know a solution. Look for any reported access to the original repository.

## Adjust the trial

| Option | Use it to |
|---|---|
| `--since 2026-01-31` | Limit the trial to recent changes |
| `--test "npm test"` | Set the test command if HX did not find it |
| `--prepare "npm ci"` | Prepare each copy for testing |
| `--with claude` or `--with codex` | Include another agent with your settings |
| `--minutes 45` | Limit the time for each run |
| `--examiner ENGINE/MODEL:EFFORT` | Choose the examiner |
| `--no-examiner` | Compare test results only |
| `--again` | Start another trial and keep the previous report |

Use `hx trial --help` for all options. Trials run unattended, so actions that require approval are refused. Trials do not send traces to Sonnia. Your [model providers](privacy.md) still receive the work they perform.
