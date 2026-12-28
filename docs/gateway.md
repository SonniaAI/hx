# Guardrails in front of your company's tools

A coding agent works with commands and files. Other agents refund an order, send an e-mail or change a record. They do that with tools, and most of these tools speak MCP, the Model Context Protocol. `hx gateway` stands between any agent and such tools:

```
agent  <->  hx gateway  <->  your servers with the tools
```

Every call is checked against your rules before it goes on, you are asked where a rule says so, and every decision is written down. A call that a rule forbids never reaches the server.

This holds as long as the agent has no other way to the tool. If it also has a shell and the password of the shop, no gateway helps.

## Set it up

```bash
hx login                                             # rules of your own need an account with the Pro plan
hx gateway add shop --env SHOP_TOKEN -- npx shop-mcp # a server that runs on your machine
hx gateway add crm https://crm.example.com/mcp --bearer CRM_TOKEN
hx gateway tools                                     # every tool, with the words that rules can use for it
hx rules edit                                        # write the rules
hx gateway check                                     # do they fit these tools?
hx gateway on                                        # Claude Code, Codex and Antigravity use the gateway from now on
```

`--env`, `--bearer` and `--header X-Api-Key=NAME` take the name of a variable, never its value. HX writes no secret into its files.

`hx gateway on` adds one server to the settings of each agent and leaves everything else as it is. If an agent also reaches tools without the gateway, HX says so. Any other agent that speaks MCP can start `hx gateway serve` itself.

## Rules about tools

```rules
Never call `refund_order` if the amount is more than 500 or no amount is given, because larger refunds need a person.
Ask before calling `refund_order` if the amount is more than 100.
Never call `refund_order` unless `get_order` has been called.
Never call `send_email` if the recipient does not end with `@example.com`.
Never call `delete_customer`.
When calling `close_order`, remember that closed orders cannot be opened again.
```

The words come from the tools. An argument `order_id` is “the order id”. `hx gateway tools` shows them all, with an example for every tool.

| The tool's description says | In a rule |
|---|---|
| a text | the order id is `A-7`; begins with, ends with, contains `x`. Capital letters make no difference |
| a number | the amount is more than 500, at least 20.50, between 10 and 20. Two decimals count |
| one of several words | the reason is damaged or late |
| true or false | notify customer is true |
| a list | the recipient is ..., for each of them; the number of recipients is more than 10 |
| an object `customer` with `country` | the customer country is `US` |

Further conditions: `get_order` has been called (earlier in this session, and it went well), the tool only reads, the tool can destroy something. The last two are what the server says about its own tool. Rely on them only if you trust the server.

**Lists.** The rules are applied to every element. One wrong recipient among three is enough to refuse the call, and an exception for one does not cover the others.

**What is left out.** If an argument is optional and the agent leaves it out, a condition about it does not hold. `hx gateway check` warns you: “`amount` can be left out; then this rule does not speak. Add: or if no amount is given”.

## When a rule asks you

If the agent's program can put questions to you, it shows this one. Otherwise the call is refused and gets a number:

```bash
hx gateway waiting      # what waits for you
hx gateway allow 3      # at a terminal, never by a program
hx gateway refuse 3
```

After that the same call with the same arguments goes through once, within a day. Every other call asks again.

## Closed when in doubt

The gateway refuses a call and says why, if

- the description of the tool does not know an argument, or its type does not fit,
- a rule compares a number that has more than two decimals,
- the description of a tool has changed and the rules have not been read with it yet,
- a rule speaks about a tool or an argument that no longer exists. Then only tools that read go through until you have looked at the rule,
- the rules cannot be read, or the decision cannot be written down.

If a server dies during a call, the agent hears that nobody knows whether the call was carried out. HX does not repeat it.

Without an account there are no rules for tools. Then every call goes through and is written down.

## Several servers

A tool keeps its name if no other server has one of that name. Otherwise it is called `SERVER__TOOL`, for example `shop__search`.

## What is written down, and what leaves your machine

Every decision is a line in `~/.hx/guard/gateway-*/decisions.jsonl`, with the arguments. This file stays on your machine. Your account gets the names of the servers, tools and arguments and their types, because it reads your rules with them. It does not get descriptions in words, values or answers.

## What it cannot do yet

- It passes on tools only, no resources and no prompts.
- A rule sees the call, not the records behind it. “If the order is older than 30 days” cannot be said unless the age is an argument.
- Two arguments cannot be compared with each other.
- An argument whose type is left open by the server cannot be used in a rule. `hx gateway tools` names it.
- “Has been called” counts per session and does not know with which arguments.
