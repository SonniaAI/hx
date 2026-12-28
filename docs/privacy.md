# What leaves your machine

## Without an account

Nothing goes to us. HX sends your requests and the parts of your code that a model asks for to the model services that you have set up, through their own programs. The rules are applied on your machine.

`hx trial` asks the server of your repository, for example github.com, once and without a sign-in whether anybody can read the project. The report has to say that.

What HX keeps lies in the folder of the project under `.hx/requests` and in `~/.hx`. Delete it whenever you like.

## With an account

`hx login` connects a machine to your account at hx.sonnia.ai. Then these things are sent, and nothing else.

**When a request has ended**, one entry for your overview:

```json
{"id": "55bc0cb5844c40d7", "began": "2026-12-28T12:19:44+0000", "kind": "change", "status": "done", "minutes": 0.94, "cents": 5.79,
 "small": "gpt-6.2-sol", "reviewer": "claude-opus-5-6", "small_cents": 4, "reviewer_cents": 2, "files": 2, "remarks": 4, "counted": 3,
 "kept": 2, "edited": 0, "taken_back": 0, "verdict": "good", "project": "fd3de096",
 "decisions": [{"time": "2026-12-28T12:20:01+0000", "action": "command", "pack": "coding.safety", "rule": "push", "kind": "ask", "outcome": "allowed by you"}]}
```

`project` is a number that is made from the path. It is the name of the folder only if you say yes to that when you log in.

**When you call `hx learn`**, one line for every file that HX has changed in this project and what became of it. Folders, endings and names are numbers. What they stand for stays on your machine:

```json
{"request": "55bc0cb5844c40d7", "kind": "change", "bad": true, "edited": false, "new": false, "deleted": false, "many": 3, "in": ["d1", "d2"], "ending": "e1", "name": "n4"}
```

**Your own rules**, as you write them, because you keep them there. A rule about `migrations/` says that you have such a folder.

**If you use `hx gateway`**, how your tools are called and which arguments they take, because your rules are read with these words. No descriptions, no values, no addresses of servers:

```json
{"servers": {"shop": [{"name": "refund_order", "mark": "9f2c61d07ab3e845", "annotations": {"destructiveHint": true},
 "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "amount": {"type": "number"}}, "required": ["order_id"]}}]}}
```

Never sent: what you ask, your code, commands, the arguments of a call, file names, answers, notes, keys, and anything that a model says.

If you delete your account at hx.sonnia.ai, all of it is deleted at once. The [privacy policy](https://hx.sonnia.ai/privacy/) says who is responsible and which rights you have.
