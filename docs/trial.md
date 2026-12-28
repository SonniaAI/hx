# A trial on your own project

```bash
cd your/project
hx trial --list                         # which past changes could be used. No model is asked
hx trial                                # ten changes, the small model alone and HX
hx trial --with claude                  # also Claude Code, as you use it today
```

HX takes commits that changed both the code and its tests, and lets each arm of the trial make the change once more. The tests that came with the commit decide. The report lies in `.hx/trial/trial.html` and `.hx/trial/trial.md`.

## What happens

1. **HX looks for changes.** They have 5 to 400 changed lines outside of tests, are spread over the time, and their tests fail before the change and pass with it. HX runs the tests to find that out.
2. **It says how many runs there will be and what they cost, and asks you.**
3. **The small model writes a request for each change**, from the commit. They stand in `.hx/trial/requests.md`. Read them and correct them: a request that says too little or gives the solution away spoils the comparison. If you delete the text of one, that change is left out.
4. **Each arm works in a fresh folder** outside of your project, with the files as they were before the change and a git history of one commit. Your later commits are not in it.
5. **The tests of the change are put in and run.** A run that breaks down is made once more. After that it counts as broken down, not as failed.

If the trial stops, call `hx trial` again. What is finished is not done again.

## Options

| Option | What it does |
|---|---|
| `--changes 10` | so many changes |
| `--since 2026-01-31` | only changes from this day on |
| `--test "npm test"` | what runs the tests, if HX does not find out. With pytest, jest, vitest, go and cargo only the test files of the change run. `{files}` stands for them in any other command |
| `--prepare "npm ci"` | what a fresh copy needs before its tests can run. Otherwise `node_modules` and `.venv` are copied from your project |
| `--with claude`, `codex`, `strong` | another arm: Claude Code or Codex with your own settings, or the reviewer of your setup alone. `claude/MODEL` names a model. Can be said more than once |
| `--most-dollars 10` | no run begins that is likely to cost more than what is left, at list prices. The last one can still go a little beyond |
| `--minutes 45` | the time for one run |
| `--again` | a new trial. The old one is kept beside it |
| `--yes` | do not ask |

## What it shows and what not

- Ten changes show a large difference, not a small one. The report gives the range in which the true share lies.
- Passing the tests does not mean that you would merge the change. The changes lie in `.hx/trial/runs`, read some of them.
- If your project is public, a model may know the finished change, or fetch it. The report says so, and lists every command that reached for the project's own repository or package.
- The models run commands with your rights, and there is no sandbox, as everywhere in HX. Nobody is asked in between: what a rule would ask you about is refused.
