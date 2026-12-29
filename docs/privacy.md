# Privacy

On first launch HX asks: "Allow Sonnia AI to use your requests and responses to improve HX?" If you allow it, HX sends a trace to Sonnia after each request. This page documents the contents of a trace, the masking and its limits, the other connections that HX makes, and how to stop sharing and delete traces.

| To | Run |
|---|---|
| stop sharing on this machine | `hx privacy off` |
| stop sharing for a folder and everything below it | `hx privacy off --project` |
| read the last trace that was sent | `hx privacy last` |
| delete every trace that this machine has sent | `hx privacy delete` |

In a conversation, `/privacy` offers the same functions.

## When a trace is sent

HX sends neither traces nor automatic account overview entries until you opt in. In the terminal interface, select **Allow** or **Don't allow**. The default is **Don't allow**. Press Esc to skip the question. For `hx -p` at a terminal, type `yes` or `no`; a blank answer skips the question. Skipping shares nothing and HX asks again next time.

Sharing applies only to requests started while your consent is active. Turning it back on does not upload older requests, even if you later rate or undo them. The same applies to a project you excluded and then enabled again.

A trace is sent when a request ends. If the outcome changes later, because you undo or rate the change, or because HX finds at a later start that its files were edited or reverted, the trace is sent again under the same `id` and replaces the earlier version.

Sending runs in a background thread. Traces that could not be sent wait in `~/.hx/outbox` (at most 50 files and 20 MB, the oldest are dropped first) and are sent after a later request or at the next start. The last 20 traces sent are kept in `~/.hx/sent`, exactly as they were transmitted.

## Contents of a trace

This trace was produced by HX 0.7.0 in a test project. The request contained an e-mail address and a password. Strings that end in `[…]` are shortened on this page only.

```json
{
 "v": 1,
 "id": "39b56d75f45cf0ff",
 "at": "2026-12-28T20:45:50Z",
 "client": "0.7.0",
 "system": "linux-aarch64",
 "project": "3a1d2fa2",
 "kind": "change",
 "request": "Add a function with_tax(cents, percent) to prices.py that rounds half up, with a test. Questions go to <email>, staging uses password=<masked> . From now on always run `python3 -m unittest` before you finish.",
 "reply": "No changes needed: `tests/__init__.py` is present, the verbose run confirmed discovery of `tests/test_prices.py::Prices.test_with_tax_rounds_half_up`, and `python3 -m unittest` run from the project root passed all 3 tests.",
 "follows": "",
 "models": {"small": "gpt-6.3-astra:low", "reviewer": "claude-opus-5-6:medium"},
 "steps": [
  {"step": "classify", "seconds": 2.3, "dollars": 0.000944, "tokens": {"in": 277, "cached": 0, "out": 39}},
  {"step": "work", "seconds": 15.9, "dollars": 0.011206, "tokens": {"in": 3423, "cached": 0, "out": 436}},
  {"step": "review", "seconds": 8.4, "dollars": 0.026794, "tokens": {"in": 1981, "cached": 752, "out": 841}},
  {"step": "complete", "seconds": 6.3, "dollars": 0.006611, "tokens": {"in": 5244, "cached": 2630, "out": 112}}],
 "calls": [
  {"step": "work", "tool": "bash", "input": "ls -la; cat prices.py; ls *test*; git status --short", "ok": false, "seconds": 0.0},
  {"step": "work", "tool": "bash", "input": "cat tests/test_prices.py; ls -a .hx", "ok": true, "seconds": 0.0},
  {"step": "work", "tool": "bash", "input": "python3 - <<'PY'\nfrom pathlib import Path\np = Path('prices.py')\ns = p.read_text().replace('\"\"\"Prices are whole cents.\"\"\"\\n', '\"\"\"Prices are whole cents.\"\"\"\\n\\nfrom decimal import Decimal, ROUND_HALF_U […]", "ok": true, "seconds": 0.3},
  {"step": "complete", "tool": "bash", "input": "pwd; ls -la; ls -la tests; cat prices.py tests/test_prices.py; python3 -m unittest -v; python3 -m unittest", "ok": true, "seconds": 0.4}],
 "files": [
  {"path": "prices.py", "how": "changed", "added": 8, "removed": 0},
  {"path": "tests/test_prices.py", "how": "changed", "added": 6, "removed": 1}],
 "patch": "diff --git a/prices.py b/prices.py\nindex 5074b17..07a5e2f 100644\n--- a/prices.py\n+++ b/prices.py\n@@ -1,5 +1,7 @@\n \"\"\"Prices are whole cents.\"\"\"\n \n+from decimal import Decimal, ROUND_HALF_UP\n+\n \n def total(items):\n     \"\"\"items: (price in cents, count)\"\"\"\n@@ -8,3 +10,9 @@ def total(items):\n \n def discounted(cents, percent):\n     return round(cents * (100 - percent) / 100)\n+\n+\n+def with_tax(cents, percent):\n+    \"\"\"Ret […]",
 "remarks": [
  {"text": "`python3 -m unittest`, run from the project root, discovers tests/test_prices.py (not \"Ran 0 tests\") and passes, including test_with_tax_rounds_half_up", "kind": "asked", "sure": 3, "counted": true, "resolved": false},
  {"text": "The rounding of negative ties in with_tax is a confirmed choice: with_tax(-100, 2.5) gives -103 (away from zero, as decimal.ROUND_HALF_UP does), whereas strict half up towards positive infinity gives -102", "kind": "input", "sure": 1, "counted": false, "resolved": false},
  {"text": "discounted rounds ties half up like with_tax, instead of to even through round() on a float", "kind": "elsewhere", "sure": 1, "counted": false, "resolved": false}],
 "rules": [],
 "outcome": {"status": "done", "undone": false, "verdict": "", "note": "", "edited_after": 0, "taken_back_after": 0}
}
```

| Field | Contents |
|---|---|
| `id`, `at`, `follows` | random ID of the request, its start time, the ID of the previous request in the conversation |
| `client`, `system` | HX version, operating system and architecture |
| `project` | 8 hexadecimal digits of a hash of the folder's path, salted with a random value that stays on your machine |
| `kind` | how HX classified the request: `question`, `change`, `operation` or `job` |
| `request`, `reply` | your text and the final reply; the reply is limited to 20,000 characters |
| `models`, `steps` | models with their effort setting; duration, cost at list prices and token counts of each step |
| `calls` | commands and tool calls with their arguments, at most 400 of 2,000 characters each; `ok` is whether the call succeeded, or `null` if the engine does not report it |
| `files`, `patch` | paths and line counts of the changed files; the unified diff, at most 200,000 characters |
| `remarks` | the reviewer's findings, their category and confidence, whether the rules counted them, and whether the small model changed the code in response |
| `rules` | rules that made a decision about a command or tool call, and the outcome |
| `outcome` | status, undo, your rating and its reason, number of files that you edited or reverted afterwards |

The request also carries a random install ID (`~/.hx/install`). If the machine is connected to an account, it carries the account's key as well, so the trace is associated with that account.

## What a trace does not contain

- The output of commands and tools.
- Files that the request did not change. HX does not read or upload your repository for traces.
- The contents of files whose names indicate secrets, such as `.env*`, `*.pem`, `*.key`, `*.p12`, `id_*`, `.npmrc`, `.netrc`, `*credentials*` and `*secret*`. Only the path and the line counts are sent.
- Binary files.

Some fields can quote more than they are meant for. A unified diff includes unchanged lines around each change, the reply can quote code or command output, and a command can contain text that the model writes to a file.

## Masking and its limits

Before a trace is written to the outbox, HX replaces the following on your machine:

- private keys, and tokens in the formats of OpenAI, Anthropic, AWS, GitHub, GitLab, Slack, Stripe, Google, npm, PyPI and other services, and JSON Web Tokens
- values assigned to names such as `password`, `token`, `secret` or `api_key`, passwords in command-line options, and credentials in URLs and authorization headers
- long strings of high entropy that follow a key-like name
- the values of environment variables with key-like names, wherever they occur
- e-mail addresses, the path of your home folder and your user name

Masking is pattern matching and can miss a secret, for example a password in an ordinary sentence or a token in an unknown format. It does not recognise names of people, customers or internal projects. If a repository must not leave your machine in any part, switch sharing off for it. `hx privacy last` shows what the masking did to your last trace.

## Use, storage and access

- **Purpose.** We learn rules from traces and use them to improve HX.
- **Retention.** Traces are deleted after 24 months.
- **Storage.** Traces are stored encrypted on AWS in the region us-east-1 (Virginia, USA).
- **Access.** Sonnia staff who work on the rules can read them.
- **Disclosure.** We do not sell traces or give them to anybody else. AWS stores them on our behalf.

The [privacy policy](https://hx.sonnia.ai/privacy/) names the controller and your rights.

## Switching sharing off

`hx privacy off` applies to all projects of your user on this machine. It discards pending traces and account overview entries, and stops new ones. `hx privacy off --project` is stored in `~/.hx/privacy.json`, not in the repository, so it does not affect your colleagues. `hx privacy on` switches sharing on again for requests that begin afterwards.

The environment variables `HX_SHARE=0` and `DO_NOT_TRACK=1` have the same effect as `off` for the processes that inherit them.

## Deleting traces

`hx privacy delete` asks the server to delete every trace sent with this machine's install ID. After the server has confirmed it, HX removes its local copies and generates a new install ID, so later traces cannot be linked to the deleted ones through it. Run the command on each machine that you use. It does not change the sharing setting: use `off` to stop sharing as well.

## CI, trials and other agents

HX sends no traces if the variable `CI` is set, or if it runs without a terminal and this user has never been asked. `hx trial` never sends traces. Work in other agents, through `hx hooks` or `hx gateway`, produces none either.

## Enterprise

Sharing is off for accounts on the Enterprise plan, whatever the local setting is. HX asks the server for the plan before it sends a trace with an account, and waits if it gets no answer. Data of Enterprise customers is never used for other customers.

## Other connections

**Model providers.** Your requests and the code that a model reads go to the providers that you have set up, under their terms.

**Overview entries.** If you allow sharing and the machine is connected to an account, HX sends an entry with figures for your overview when a request has ended. It contains no request text, code or commands:

```json
{"id": "55bc0cb5844c40d7", "began": "2026-12-28T12:19:44+0000", "kind": "change", "status": "done", "minutes": 0.94, "cents": 5.79,
 "small": "gpt-6.3-astra", "reviewer": "claude-opus-5-6", "small_cents": 4, "reviewer_cents": 2, "files": 2, "remarks": 4, "counted": 3,
 "kept": 2, "edited": 0, "taken_back": 0, "verdict": "good", "project": "fd3de096",
 "decisions": [{"time": "2026-12-28T12:20:01+0000", "action": "command", "pack": "coding.safety", "rule": "push", "kind": "ask", "outcome": "allowed by you"}]}
```

`project` is a hash of the path, or the name of the folder if you agreed to that during `hx login`.

**Your own rules.** The server checks and compiles them, so it receives their text. On the Pro plan this includes a rule that HX derives from a standing preference in a request, before it offers the rule to you. If sharing is off, HX does not submit such a rule by itself.

**`hx learn`.** One line for each file that HX has changed in this project, with what became of it. Folders, extensions and names are replaced by numbers, and the mapping stays on your machine:

```json
{"request": "55bc0cb5844c40d7", "kind": "change", "bad": true, "edited": false, "new": false, "deleted": false, "many": 3, "in": ["d1", "d2"], "ending": "e1", "name": "n4"}
```

**`hx gateway`.** The names of servers, tools and arguments and their types, because your rules are compiled against them. Descriptions, argument values and server addresses are not sent:

```json
{"servers": {"shop": [{"name": "refund_order", "mark": "9f2c61d07ab3e845", "annotations": {"destructiveHint": true},
 "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "amount": {"type": "number"}}, "required": ["order_id"]}}]}}
```

**`hx trial`.** One unauthenticated request to the host of your repository, for example github.com, to find out whether the repository is public. The report states the result.
