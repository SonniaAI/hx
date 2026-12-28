# A trial on your own project

```bash
cd your/project
hx trial --list                         # which past changes could be used. No model is asked
hx trial                                # ten changes, the small model alone and HX
hx trial --with claude                  # also Claude Code, as you use it today
```

HX takes commits that changed both the code and its tests, and lets each arm of the trial make the change once more. The tests that came with the commit decide whether it works, and a strong model, the examiner, says whether anything is missing. The report lies in `.hx/trial/trial.html` and `.hx/trial/trial.md`.

## What happens

1. **HX looks for changes.** They have 5 to 400 changed lines outside of tests, are spread over the time, and their tests fail before the change and pass with it. HX runs the tests to find that out.
2. **It says how many runs there will be and what they cost, and asks you.**
3. **The small model writes a request for each change**, from the commit. They stand in `.hx/trial/requests.md`. Read them and correct them: a request that says too little or gives the solution away spoils the comparison. If you delete the text of one, that change is left out.
4. **The examiner writes the must-haves**: what a maintainer would insist on before merging, for each change, from the real commit and before it sees any result. They stand in `.hx/trial/must-haves.md`, and you can correct them like the requests.
5. **Each arm works in a fresh folder** outside of your project, with the files as they were before the change and a git history of one commit. Your later commits are not in it.
6. **The tests of the change are put in and run.** A run that breaks down is made once more. After that it counts as broken down, not as failed.
7. **The examiner holds each result against the must-haves**, without being told which arm made it.

## Could it be merged?

Tests show that the main case works. They seldom show what was forgotten: the same thing at a second place, an error that nobody handles, an old behaviour that is lost. So the report has two columns. *Tests passed* is what the tests say. *Could be merged* means that the tests passed and every must-have is met. Below each change stands what is missing, a line for each point.

- **The must-haves** say what has to hold, not how it is done. The examiner holds the real commit against its own list as well, and what the real commit does not meet is not counted. Neither is what nobody could have known from the request and the project. Both stay in the file, marked with `not met by the real commit:` and `not foreseeable:`. Take the mark away, and the point counts.
- **If you change a must-have**, call `hx trial` again: the results of that change are judged anew, and no run is made again. If you delete all points under a heading, this measure leaves the change out.
- **The judge reads the request, the real change, the change of the arm with the code around it, and the list.** It does not learn the name of the arm, its price or its time, and lock files, generated files, tests and the folders of coding agents are taken out. It reads twice, the second time with the points in the opposite order. Where the two disagree, a third reading decides.
- **Who examines?** A strong model that is ready on your machine and is not the reviewer of HX. If there is no other one, the reviewer does it, and the plan and the report say so: HX is then examined by the model that has helped it, and looks better than it is. `--examiner` names a model. The choice holds for the whole trial.
- **It is the judgement of a model**, not of a maintainer. The lists can ask for too much, and a verdict can be wrong. Read some of them. What the examiner costs stands by itself and is in no arm's price, but it counts toward `--most-dollars`.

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
| `--examiner ENGINE/MODEL:EFFORT` | who says whether a change is complete, for example `claude/claude-opus-5-6:medium` |
| `--no-examiner` | only the tests count |
| `--again` | a new trial. The old one is kept beside it |
| `--yes` | do not ask |

## What it shows and what not

- Ten changes show a large difference, not a small one. The report gives the range in which the true share lies.
- Neither passing the tests nor the word of the examiner means that you would merge the change. The changes lie in `.hx/trial/runs`, read some of them.
- If your project is public, a model may know the finished change, or fetch it. The report says so, and lists every command that reached for the project's own repository or package.
- The models run commands with your rights, and there is no sandbox, as everywhere in HX. Nobody is asked in between: what a rule would ask you about is refused.
