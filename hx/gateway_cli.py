"""The commands of `hx gateway`.

    hx gateway add NAME -- COMMAND ARGS        a server that runs here            --env NAME   a variable that it needs
    hx gateway add NAME https://...            a server on the web                --bearer NAME, --header X-Key=NAME   variables that hold its token
    hx gateway remove NAME | list
    hx gateway tools [NAME]                    every tool, the words that rules can use for it, and an example. --team: for the rules of your team
    hx gateway check                           do your rules fit these tools?     --team
    hx gateway waiting                         calls that wait for you
    hx gateway allow 3 | refuse 3              lets this call through once, or not at all
    hx gateway on | off [claude codex antigravity]
    hx gateway serve                           what an agent starts
"""
from __future__ import annotations

import os
import re
import sys
import time
from typing import Any

from . import account, connect, gateway, mcp, place
from .account import AccountError
from .waiting import Waiting

WHAT = ("add", "remove", "list", "tools", "check", "waiting", "allow", "refuse", "on", "off", "serve")
NAME = r"[a-z0-9](?:[a-z0-9-]|_(?!_)){0,39}"
VARIABLE = r"[A-Za-z_][A-Za-z0-9_]*"


def fail(text: str) -> int:
    print(text, file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    what, rest = (argv[0] if argv else ""), argv[1:]
    if what not in WHAT:
        return fail((__doc__ or "").strip()) if what not in ("", "help", "-h", "--help") else print((__doc__ or "").strip()) or 0
    if what == "serve":
        return gateway.serve()
    try:
        return {"add": add, "remove": remove, "list": show, "tools": tools, "check": check, "waiting": waiting, "allow": lambda r: answer(r, True), "refuse": lambda r: answer(r, False), "on": lambda r: switch(r, True), "off": lambda r: switch(r, False)}[what](rest)
    except (gateway.Closed, AccountError) as exc:
        return fail(str(exc))


# ------------------------------------------------------------------------------------------------------------------------------------- the servers
def add(rest: list[str]) -> int:
    head, command = (rest[:rest.index("--")], rest[rest.index("--") + 1:]) if "--" in rest else (rest, [])
    words: list[str] = []
    new: dict[str, Any] = {}
    todo = list(head)
    while todo:
        w = todo.pop(0)
        if w in ("--env", "--bearer", "--header"):
            value = todo.pop(0) if todo else ""
            header, _, name = value.rpartition("=") if w == "--header" else ("", "", value)
            if not re.fullmatch(VARIABLE, name) or w == "--header" and not re.fullmatch(r"[A-Za-z0-9-]+", header):
                return fail(f"{w} wants the name of a variable, not its value: HX does not write secrets into its files. For example: {w} {'X-Api-Key=SHOP_KEY' if w == '--header' else 'SHOP_TOKEN'}")
            if w == "--env":
                new.setdefault("env", []).append(name)
            elif w == "--bearer":
                new["bearer"] = name
            else:
                new.setdefault("headers", {})[header] = name
        else:
            words.append(w)
    if not words or len(words) != (1 if command else 2):
        return fail("hx gateway add NAME -- COMMAND ARGS, or: hx gateway add NAME https://...")
    name = words[0]
    if not re.fullmatch(NAME, name):
        return fail("The name of a server has small letters, digits, - and _, for example shop")
    there = gateway.servers()
    if name in there:
        return fail(f"There is a server “{name}” already. Take it out first: hx gateway remove {name}")
    if command:
        if "bearer" in new or "headers" in new:
            return fail("--bearer and --header are for servers on the web. A program gets its variables with --env NAME")
        new |= {"command": command, "folder": os.getcwd()}
    else:
        why = mcp.fine_address(words[1])
        if why or "env" in new:
            return fail(why or "--env is for a program. A server on the web gets its token with --bearer NAME")
        new["url"] = words[1]
    place.write(gateway.path(), {"servers": there | {name: new}}, private=True)
    print(f"Added: {name}  {reached(new)}")
    b = look_at({name: new})[name]
    if b.trouble:
        print(f"It cannot be used yet: {b.trouble}")
    else:
        print(f"It has {len(b.tools)} tools. What rules can say about them: hx gateway tools {name}")
    on = [connect.places()[a][0] for a in connect.places() if connect.connected(a)]
    print(f"{', '.join(on)} will see it after a new start." if on else "Now connect your agents: hx gateway on")
    return 0


def remove(rest: list[str]) -> int:
    there = gateway.servers()
    if len(rest) != 1 or rest[0] not in there:
        return fail(f"Which one? {', '.join(there) or 'There is no server.'}")
    place.write(gateway.path(), {"servers": {k: v for k, v in there.items() if k != rest[0]}}, private=True)
    print(f"Removed: {rest[0]}")
    if account.mine().get("key"):
        got = gateway.describe({}, [rest[0]], always=True)
        looks(got.get("look") or [])
    return 0


def reached(s: dict[str, Any]) -> str:
    named = connect.variables({"": s})
    return (s.get("url") or " ".join(s["command"])) + (f"  (needs {', '.join(n for n in named if n != 'HX_KEY')})" if any(n != "HX_KEY" for n in named) else "")


def show(rest: list[str]) -> int:
    there = gateway.servers()
    for name, s in there.items():
        print(f"{name:14} {reached(s)}")
    if not there:
        print("There is no server yet. hx gateway add NAME -- COMMAND ARGS")
    print()
    for agent, (title, _) in connect.places().items():
        print(f"{title:14} {'goes through the gateway' if connect.connected(agent) else 'does not use the gateway' if connect.used(agent) else 'not on this machine'}")
        round_it(agent)
    return 0


def look_at(settings: dict[str, dict[str, Any]]) -> dict[str, gateway.Behind]:
    """connects to the servers and reads their tools"""
    g = gateway.Gateway(lambda _: None, settings, tell=lambda _: None)
    for b in g.behind.values():
        g._begin(b)
    g.tools()
    g.close()
    return g.behind


# -------------------------------------------------------------------------------------------------------------------------------- words and rules
def sent(rest: list[str]) -> tuple[dict[str, gateway.Behind], dict[str, Any], str]:
    """the servers as they are now, and what the account says about their tools"""
    of = "team" if "--team" in rest else "you"
    behind = look_at(gateway.servers())
    for b in behind.values():
        if b.trouble:
            print(f"{b.name}: {b.trouble}\n")
    if not account.mine().get("key"):
        return behind, {}, of
    return behind, gateway.describe({b.name: [t.about for t in b.tools] for b in behind.values() if not b.trouble}, of=of, always=True), of


def tools(rest: list[str]) -> int:
    behind, got, _ = sent(rest)
    wanted = [r for r in rest if r != "--team"]
    if not account.mine().get("key"):
        for b in behind.values():
            for t in b.tools:
                print(f"{t.called}  ({b.name})")
        print("\nRules about these tools, and the words for them, need an account: hx login")
        return 0
    for t in got.get("tools") or []:
        if t["server"] not in behind or wanted and t["server"] not in wanted and t["called"] not in wanted:
            continue
        print(f"{t['called']}  ({t['server']}{', only reads' if t['reads'] else ', can destroy something' if t['destroys'] else ''})")
        for w in t["words"]:
            print(f"    {w['say']:32} {w['kind']}{', can be left out' if w.get('optional') else ''}")
        if t["closed"]:
            print(f"    Rules cannot look into: {', '.join(t['closed'])}")
        print(f"    For example: {t['example']}\n")
    looks(got.get("look") or [])
    return 0


def looks(rows: list[dict[str, Any]]) -> None:
    if rows:
        print("Until you have looked at these rules, only tools that read go through. Change the rules, or save them again as they are: hx rules edit")
        for r in rows:
            print(f"  {r['text']}\n      {r['why']}")


def check(rest: list[str]) -> int:
    behind, got, of = sent(rest)
    if not account.mine().get("key"):
        print("This machine has no account, so there are no rules for tools: every call goes through and is written down. hx login")
        return 1
    bad = any(b.trouble for b in behind.values()) or bool(got.get("look"))
    looks(got.get("look") or [])
    pack = next((p for p in account.kept_rules().get("packs") or [] if p.get("of") == of), None)
    if not pack:
        print("There are no rules yet. What they can say: hx gateway tools")
        return int(bad)
    x = account.call("POST", "/v1/rules/check", {"text": pack.get("text") or "", "of": of})
    for f in x.get("findings") or []:
        print(f"{'line ' + str(f['line']) + ': ' if f.get('line') else ''}{f['text']}")
    bad = bad or not x.get("ok")
    n = sum(len(b.tools) for b in behind.values())
    print("The rules need a look." if bad else f"The rules can be read, and they fit the {n} tools.")
    for agent in connect.places():
        round_it(agent)
    return int(bad)


# --------------------------------------------------------------------------------------------------------------------------------- calls that wait
def ago(t: float) -> str:
    m = int((time.time() - t) / 60)
    return "just now" if m < 1 else f"{m} minutes ago" if m < 120 else f"{m // 60} hours ago"


def tell_call(c: dict[str, Any]) -> None:
    print(f"{c['number']:4}  {c['call']}\n      {ago(c['time'])}, {({'waiting': 'waits for you', 'allowed': 'allowed, not made again yet', 'refused': 'refused'})[c['state']]}")
    for _, _, say in c["rules"]:
        print(f"      {say}")


def waiting(rest: list[str]) -> int:
    calls = Waiting().list()
    for c in calls:
        tell_call(c)
    print("\nhx gateway allow NUMBER, or refuse NUMBER" if calls else "No call waits for you.")
    return 0


def answer(rest: list[str], yes: bool) -> int:
    """An agent with a shell could allow its own calls, so a yes has to be typed at a terminal"""
    if len(rest) != 1 or not rest[0].isdigit():
        return fail("Which one? hx gateway waiting")
    c = next((c for c in Waiting().list() if c["number"] == int(rest[0])), None)
    if c is None:
        return fail(f"No call waits under the number {rest[0]}: hx gateway waiting")
    if yes:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return fail("A call can only be allowed at a terminal, by you and not by a program.")
        tell_call(c)
        if input("Allow it once? [y/N] ").strip().lower() not in ("y", "yes", "j", "ja", "o", "oui", "s", "si", "sí"):
            print("It still waits.")
            return 1
    Waiting().answer(c["number"], yes)
    print("Allowed once, for a day. Tell the agent to make the call again." if yes else "Refused.")
    return 0


# --------------------------------------------------------------------------------------------------------------------------------------- the agents
def round_it(agent: str) -> None:
    names = connect.others(agent)
    if names and connect.connected(agent):
        print(f"  {connect.places()[agent][0]} also reaches {', '.join(names)} without the gateway. No rule holds there. Add these servers to the gateway and take them out of {connect.places()[agent][1]}")


def switch(rest: list[str], on: bool) -> int:
    known = connect.places()
    if any(r not in known for r in rest):
        return fail(f"hx gateway on | off, and if you like one of: {', '.join(known)}")
    there = gateway.servers()
    if on and not there:
        return fail("There is no server yet. hx gateway add NAME -- COMMAND ARGS")
    for agent in rest or known:
        if rest or not on or connect.used(agent):
            if on or connect.connected(agent):
                print(connect.switch(agent, on, there))
            round_it(agent)
    if on:
        print("Start the agents again. Their settings are read when they start.")
    return 0

