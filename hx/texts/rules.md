# Rules

HX is held together by rules. They say which step comes next, which remarks of a reviewer count, when a job is done, and what an agent must not do. You can read every one of them: `hx rules` says them in English, `hx rules code` shows the text.

The coding pack comes with HX and is free. Rules of your own need an account with the Pro plan (`hx login`, then `hx rules edit`). They are checked before they hold, and afterwards they are applied on your machine, also without a connection.

## A first rule

```
lock old_migrations "Written migrations are history"
  on edit
  when file.path like "migrations/*"
  unless file.new
  say "Write a new migration instead of changing an old one."
```

HX reads it back to you: *When a command has created, changed or deleted a file, this is not allowed if the path of the file begins with "migrations/", unless the file is new.* If that is not what you meant, the rule is wrong, not the sentence.

If you would rather say it in your own words: `hx rules add "never touch old migrations"`. One of your models writes the rule, the server checks it, and you confirm the sentence.

## The three kinds

| Kind | What happens |
|---|---|
| `lock` | It does not happen. A command is not run, a changed file is put back, the work does not end. The agent hears what stands after `say` |
| `ask` | You are asked first, with what stands after `say`. If nobody is there to answer, it does not happen |
| `remind` | The agent hears what stands after `say`, once in a request, and goes on |

Each is `on` one or more of these:

| `on` | When |
|---|---|
| `command` | before a command runs |
| `edit` | after a command has created, changed or deleted a file |
| `finish` | when the agent wants to end |

## The parts of a rule

```
KIND name "what it is for"
  on command, edit, finish
  when CONDITION
  unless CONDITION
  say "TEXT"
```

The name is one word in small letters. The sentence behind it, `when` and `unless` may be left out. Line breaks mean nothing, and `#` begins a comment.

## What a rule can look at

| Fact | What it is | Can be used |
|---|---|---|
| `command.runs` | what the command runs: `"git"`, `"git push"`, `"git push --force"`, `"rm -r build"`. True for every program in the line, also behind `sudo`, in `bash -c` or in `$( )` | on command |
| `command.names` | a file that the command names, from the folder of the project (`"src/a.py"`) or from your home (`"~/.ssh/config"`) | on command |
| `command.text` | the whole command | on command |
| `file.path` | the path of the file, from the folder of the project | on edit |
| `file.new`, `file.deleted` | the file was created, was deleted | on edit |
| `changed` | a file that was changed in this request | everywhere |
| `files_changed` | how many files were changed in this request | everywhere |
| `did` | something that was run in this request: `did = "pytest"` | everywhere |
| `passed` | something that was run without an error since the last change to a file | everywhere |
| `request.kind` | `question`, `change` or `job` | everywhere |
| `branch` | the branch that is checked out | everywhere |
| `minutes`, `cost` | the time since the request began; what it has cost so far | everywhere |

## Conditions

```
command.runs = "git push"                          the same text
command.runs in ("npm publish", "yarn publish")    one of several
file.path like "src/*"                             * stands for anything, ? for one character
file.path like ("*.env", "secrets/*")              one of several patterns
files_changed > 20      minutes >= 30      cost > $2.50
file.new                not file.new
file.path like "src/*" and not passed = "npm test"
(branch = "main" or branch like "release/*") and files_changed > 0
```

`and` binds more strongly than `or`. Texts stand in quotation marks, words from a list such as `change` do not. A text has to fit as a whole: `like "test"` is only `test`, `like "*test*"` is everything with `test` in it.

## Examples

```
# The tests have to pass before the work is done
lock tests_first
  on finish
  when files_changed > 0
  unless passed like "*pytest*"
  say "Run the tests with pytest. They have to pass after your last change."

# Large changes are talked about first
ask large
  on edit
  when files_changed > 20
  say "More than 20 files were changed in this request."

lock main
  on command
  when command.runs = "git commit" and branch in ("main", "master")
  say "Nothing is committed to the main branch. Make a branch first."

ask new_packages
  on command
  when command.runs in ("npm install", "pip install", "uv add", "cargo add")
  say "This adds a package."

remind money
  on edit
  when file.path like "billing/*"
  say "Amounts are whole cents here, never floating point."
```

## What the check finds

Before rules hold, they are checked against each other: a rule that can never speak, one that another one makes superfluous, a question about something that is locked anyway, a fact that does not exist. Every message names the line. For each rule there is a case in which it speaks, so you can see that it does what you wanted.

## What rules cannot do

A rule sees a command as it stands there. It does not see what a script does inside, or a command that is put together while it runs. Rules about files are the stronger ones: whatever changed the file, it is put back. Files that git ignores are not watched.

And HX runs on your machine, with your rights. Whoever works at that machine can switch it off. What must hold for everybody belongs into the CI as well: `hx check` holds the changes of a branch against the rules about files.
