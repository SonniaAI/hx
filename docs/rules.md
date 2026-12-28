# Rules

HX is held together by rules. They say which step comes next, which remarks of a reviewer count, when a job is done, and what an agent must not do. Every one of them has the same form: if this, then that, unless something else. `hx rules` says them in plain English, `hx rules code` shows them as they are written.

The coding pack comes with HX and is free. Rules of your own need an account with the Pro plan (`hx login`, then `hx rules edit`). They are checked before they hold, and afterwards they are applied on your machine, also without a connection.

## A first rule

```
rule old_migrations "Written migrations are history"
  if the agent changes "migrations/*"
  then refuse "Write a new migration instead of changing an old one."
  unless the file is new
```

HX reads it back to you: *When the agent has created, changed or deleted a file, HX refuses if the path of the file begins with "migrations/", unless the file is new.* If that is not what you meant, the rule is wrong, not the sentence.

If you would rather say it in your own words: `hx rules add "never touch old migrations"`. One of your models writes the rule, the server checks it, and you confirm the sentence.

## If the agent does something

| Behind `if` | When the rule is asked |
|---|---|
| `the agent runs "git push"` | before a command runs |
| `the agent changes "src/*"` | after a command has created, changed or deleted a file |
| `the agent finishes` | when the agent wants to end |

## Then refuse, ask or remind

| Behind `then` | What happens |
|---|---|
| `refuse "why"` | It does not happen. A command is not run, a changed file is put back, the work does not end. The agent hears the reason |
| `ask "what"` | You are asked first, with this text. If nobody is there to answer, it does not happen |
| `remind "of what"` | The agent hears the text, once in a request, and goes on |

## The parts of a rule

```
rule NAME "what it is for"
  if CONDITION
  then refuse "TEXT"
  unless CONDITION
```

The name is one word in small letters. The sentence behind it and `unless` may be left out. Line breaks mean nothing, and `#` begins a comment.

## What a rule can look at

| Condition | What it is | Can be used |
|---|---|---|
| `the agent runs "git push"` | what the command runs: `"git"`, `"git push"`, `"git push --force"`, `"rm -r build"`. True for every program in the line, also behind `sudo`, in `bash -c` or in `$( )` | for commands |
| `the command names "src/a.py"` | a file that the command names, from the folder of the project or from your home (`"~/.ssh/config"`) | for commands |
| `command.text is "*--force*"` | the whole command | for commands |
| `the agent changes "src/*"` | the path of the file, from the folder of the project. The same as `file.path is "src/*"` | for files |
| `the file is new`, `the file is deleted` | the file was created, was deleted | for files |
| `"src/*" was changed` | a file that was changed in this request | everywhere |
| `files_changed > 5` | how many files were changed in this request | everywhere |
| `"npm install" was run` | something that was run in this request | everywhere |
| `"npm test" has passed` | something that was run without an error since the last change to a file | everywhere |
| `request.kind is change` | `question`, `change` or `job` | everywhere |
| `the branch is "main"` | the branch that is checked out | everywhere |
| `minutes > 30`, `cost > $2` | the time since the request began; what it has cost so far | everywhere |

## Conditions

```
the agent runs "git push"                              the same text
the agent runs "npm publish" or "yarn publish"         one of several
the agent changes "src/*"                              * stands for anything
the agent changes "*.env" or "secrets/*"               one of several patterns
files_changed > 20      minutes >= 30      cost > $2.50
the file is new                    the file is not new
"npm test" has passed              not "npm test" has passed
(the branch is "main" or files_changed > 20) and minutes > 5
```

`and` binds more strongly than `or`. Texts stand in quotation marks, words from a list such as `change` do not. A text has to fit as a whole: `"test"` is only `test`, `"*test*"` is everything with `test` in it. If you mean the star itself, write `\*`. `the` and `a` are there for the reader and may be left out.

## Examples

```
# The tests have to pass before the work is done
rule tests_first
  if the agent finishes and files_changed > 0
  then refuse "Run the tests with pytest. They have to pass after your last change."
  unless "*pytest*" has passed

# Large changes are talked about first
rule large
  if the agent changes a file and files_changed > 20
  then ask "More than 20 files were changed in this request."

rule main
  if the agent runs "git commit" and the branch is "main" or "master"
  then refuse "Nothing is committed to the main branch. Make a branch first."

rule new_packages
  if the agent runs "npm install", "pip install", "uv add" or "cargo add"
  then ask "This adds a package."

rule money
  if the agent changes "billing/*"
  then remind "Amounts are whole cents here, never floating point."
```

## What the check finds

Before rules hold, they are checked against each other: a rule that can never speak, one that another one makes superfluous, a question about something that is refused anyway, a fact that does not exist. Every message names the line. For each rule there is a case in which it speaks, so you can see that it does what you wanted.

## What rules cannot do

A rule sees a command as it stands there. It does not see what a script does inside, or a command that is put together while it runs. Rules about files are the stronger ones: whatever changed the file, it is put back. Files that git ignores are not watched.

And HX runs on your machine, with your rights. Whoever works at that machine can switch it off. What must hold for everybody belongs into the CI as well: `hx check` holds the changes of a branch against the rules about files.
