# Rules for MCP tools

Use `hx gateway` to check actions such as issuing a refund or sending an email before an agent calls a connected tool. The gateway works with tools that use the Model Context Protocol (MCP).

The free gateway logs calls. Enforcing your own rules requires Pro. Rules protect only calls that go through the gateway. Remove direct access to the same tools if you need to require approval.

## Connect a tool

1. Run `hx login` to connect your HX account.
2. Add your server. Replace the example address and name with your own. Pass the **name** of the environment variable that holds the token, never the token itself.

```sh
hx gateway add shop https://shop.example.com/mcp --bearer SHOP_TOKEN
hx gateway tools
```

For a local server, use `hx gateway add shop --env SHOP_TOKEN --` followed by the command that starts your server. `hx gateway tools` lists available tools and the words you can use in a rule.

## Set a refund limit

Run `hx rules edit`. If the shop has a `refund_order` tool with an `amount` field, you could use:

```rules
Never call `refund_order`
  if the amount is more than 500 or no amount is given,
  because larger refunds need a person.

Ask before calling `refund_order`
  if the amount is more than 100.
```

A refund of 80 can proceed. A refund of 150 needs your approval. HX refuses 600 or a request without an amount. Check whether your tool uses whole currency units or cents before choosing limits.

## Check and enable the rules

```sh
hx gateway check
hx gateway on
```

HX registers the gateway in Claude Code, Codex and Antigravity. Other MCP clients can start `hx gateway serve`. If HX reports a direct connection to the same server, check the agent's settings before relying on the rules.

## Approve a request

Answer in your agent if it can ask you. Otherwise run `hx gateway waiting` in a terminal and check the pending call. Use its number in **one** of these commands:

- `hx gateway allow 3` permits one matching call within 24 hours.
- `hx gateway refuse 3` declines the request.

## If a call stops

- **Missing information:** a rule can only check arguments the tool receives. Include an explicit condition for missing values, as in the refund example.
- **A tool changed:** run `hx gateway tools`, update the rule, then run `hx gateway check` again. HX can refuse calls it cannot check or log.
- **Unknown outcome:** check the result with the service before trying again. HX does not repeat a call automatically, as it may already have taken effect.

## More examples

Use these separately if your tools offer the matching actions. The first checks for a previous lookup in this session, not whether the order IDs match.

```rules
Never call `refund_order`
  unless `get_order` has been called.

Never call `send_email`
  if the recipient does not end with `@example.com`.

Never call `delete_customer`.

When calling `close_order`,
  remember that closed orders cannot be opened again.
```

## Privacy

The decision log in `~/.hx/guard/gateway-*/decisions.jsonl` includes the arguments of each call. Keep it private. Your HX account receives server, tool and argument names and types for rule checks, not argument values or results. Gateway calls do not create shared request traces. [Privacy](privacy.md)
