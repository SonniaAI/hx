# Gateway: rules for MCP tools

Coding agents act through commands and files. Other agents issue refunds, send e-mail or modify records, usually through tools that speak MCP, the Model Context Protocol. `hx gateway` is an MCP proxy between an agent and the servers that provide such tools:

```
agent  <->  hx gateway  <->  your MCP servers
```

The gateway evaluates your rules on every call before it forwards the call, asks you where a rule requires it, and logs every decision. A call that a rule forbids never reaches the server.

The guarantee covers only calls that pass through the gateway. An agent that also has a shell and the credentials of the service can bypass it.

## Setup

```bash
hx login                                             # your own rules require the Pro plan
hx gateway add shop --env SHOP_TOKEN -- npx shop-mcp # a server started on your machine
hx gateway add crm https://crm.example.com/mcp --bearer CRM_TOKEN
hx gateway tools                                     # every tool with the terms that rules can use
hx rules edit                                        # write the rules
hx gateway check                                     # validate the rules against the schemas of these tools
hx gateway on                                        # register the gateway in Claude Code, Codex and Antigravity
```

`--env`, `--bearer` and `--header X-Api-Key=NAME` take the name of an environment variable, never its value. HX stores no secrets in its files.

`hx gateway on` adds one server to the settings of each agent and preserves the rest of the file. If an agent can also reach tools without the gateway, HX reports it. Any other MCP client can start `hx gateway serve` as a server.

## Rules about tools

```rules
Never call `refund_order`
  if the amount is more than 500 or no amount is given,
  because larger refunds need a person.

Ask before calling `refund_order`
  if the amount is more than 100.

Never call `refund_order`
  unless `get_order` has been called.

Never call `send_email`
  if the recipient does not end with `@example.com`.

Never call `delete_customer`.

When calling `close_order`,
  remember that closed orders cannot be opened again.
```

The terms are derived from the input schema of each tool: the argument `order_id` becomes "the order id". `hx gateway tools` lists them with an example for every tool.

| Type in the schema | Conditions in a rule |
|---|---|
| string | the order id is `A-7`; begins with, ends with, contains `x`. Comparisons are case-insensitive |
| number | the amount is more than 500, at least 20.50, between 10 and 20. Two decimal places are supported |
| enum | the reason is damaged or late |
| boolean | notify customer is true |
| array | the recipient is ..., evaluated for each element; the number of recipients is more than 10 |
| object `customer` with the property `country` | the customer country is `US` |

Further conditions: `get_order` has been called (earlier in this session and without an error), the tool only reads, the tool can destroy something. The last two are annotations that the server declares for its own tools, so rely on them only if you trust the server.

**Arrays.** Rules are evaluated for every element. One forbidden recipient among three is sufficient to refuse the call, and an exception for one element does not extend to the others. If a rule compares a string with an e-mail address or a domain, as in "ends with `@example.com`", every address in the string is evaluated as well: `eve@example.org, ann@example.com` is refused.

**Omitted arguments.** If the agent omits an optional argument, a condition about it is false and the rule does not apply. `hx gateway check` warns about such rules and suggests the addition "or no amount is given".

## Confirmations

If the MCP client supports elicitation, it shows the question. Otherwise the gateway refuses the call and assigns it a number:

```bash
hx gateway waiting      # calls that await a decision
hx gateway allow 3      # only at a terminal, so that an agent cannot approve its own call
hx gateway refuse 3
```

An approval is valid for one call with identical arguments within 24 hours. Any other call requires a new decision.

## Failure behaviour

The gateway fails closed. It refuses a call and reports the reason if

- an argument is not part of the tool's schema or has the wrong type,
- a rule compares a number with more than two decimal places,
- the schema of a tool has changed and the rules have not been compiled against it yet,
- a rule refers to a tool or an argument that no longer exists; until you correct the rule, only read-only tools are forwarded,
- the rules cannot be loaded or the decision cannot be logged.

If a server terminates during a call, the agent is told that the outcome is unknown. HX does not retry the call, because it may already have taken effect.

Without an account there are no rules for tools; the gateway then forwards and logs every call.

## Several servers

A tool keeps its name if the name is unique across all servers. Otherwise it is exposed as `SERVER__TOOL`, for example `shop__search`.

## Logging and privacy

Every decision is appended to `~/.hx/guard/gateway-*/decisions.jsonl` together with the arguments of the call. This file stays on your machine. Your account receives the names of servers, tools and arguments and their types, because the server needs them to compile your rules. It does not receive tool descriptions, argument values or results. Calls through the gateway produce no traces.

## Limits

- The gateway forwards tools only, not resources or prompts.
- A rule sees the call, not the records behind it. "If the order is older than 30 days" can be expressed only if the age is an argument.
- Two arguments cannot be compared with each other.
- An argument without a declared type cannot be used in a rule. `hx gateway tools` lists such arguments.
- "Has been called" is tracked per session and disregards the arguments of the earlier call.
