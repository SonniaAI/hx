"""Puts the gateway into the settings of the agents on this machine, or takes it out again. Everything else in these files stays as it is, and the
file as it was lies next to it with the ending .before-hx."""
from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from . import hook, place

BEGIN, END = "# >>> hx gateway: this part is written by `hx gateway on` and taken out by `hx gateway off`", "# <<< hx gateway"


class Alone(ValueError):
    """the file is left as it is; the message says why"""


def command() -> list[str]:
    return [sys.executable, "-I", "-m", "hx", "gateway", "serve"]


def entry() -> dict[str, Any]:
    """HX_HOME and HX_URL say where HX looks and hold no secret"""
    return {"command": command()[0], "args": command()[1:], "env": {k: os.environ[k] for k in ("HX_HOME", "HX_URL") if os.environ.get(k)}}


def places() -> dict[str, tuple[str, Path]]:
    home, claude = Path.home(), os.environ.get("CLAUDE_CONFIG_DIR")
    return {
        "claude": ("Claude Code", (Path(claude) if claude else home) / ".claude.json"),
        "codex": ("Codex", Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml"),
        "antigravity": ("Antigravity", home / ".gemini" / "config" / "mcp_config.json"),
    }


def _json(old: str, on: bool, more: dict[str, Any]) -> str:
    try:
        d = json.loads(old) if old.strip() else {}
        if not isinstance(d, dict) or not isinstance(d.get("mcpServers", {}), dict):
            raise ValueError("no object")
    except ValueError as exc:
        raise Alone(f"it is not valid JSON ({exc})") from None
    there = d.get("mcpServers") or {}
    if "hx" in there and "gateway" not in (there["hx"].get("args") or []):
        raise Alone("it already defines another server named hx")
    if on:
        d["mcpServers"] = there | {"hx": more | entry()}
    elif "hx" in there:
        del there["hx"]
    else:
        return old
    return json.dumps(d, indent=2, ensure_ascii=False) + "\n"


def _toml(old: str, on: bool, names: list[str]) -> str:
    """Python before 3.11 cannot read TOML, so the part of HX stands between two lines of its own at the end of the file"""
    rest = re.sub(rf"\n?{re.escape(BEGIN)}\n.*?{re.escape(END)}\n?", "", old, flags=re.S)
    if BEGIN in rest or END in rest:
        raise Alone("the section written by HX was edited manually; remove it manually")
    if on and re.search(r"""^\s*\[\s*mcp_servers\s*\.\s*["']?hx["']?\s*[\].]""", rest, re.M):
        raise Alone("it already defines another server named hx")
    if not on:
        return rest
    e = entry()
    text = [BEGIN, "[mcp_servers.hx]", f"command = {json.dumps(e['command'])}", f"args = {json.dumps(e['args'])}", f"env = {{ {', '.join(f'{k} = {json.dumps(v)}' for k, v in e['env'].items())} }}",
            f"env_vars = {json.dumps(names)}", "startup_timeout_sec = 60", "tool_timeout_sec = 960", END]
    new = f"{rest.rstrip()}\n\n" * bool(rest.strip()) + "\n".join(text) + "\n"
    try:
        import tomllib
        tomllib.loads(new)
    except ImportError:
        pass
    except ValueError as exc:
        raise Alone(f"the result would not be valid TOML ({exc})") from None
    return new


def variables(servers: dict[str, dict[str, Any]]) -> list[str]:
    """the variables that the servers need. Codex passes on only what is named"""
    return sorted({n for s in servers.values() for n in [*(s.get("env") or []), *(s.get("headers") or {}).values(), *[s.get("bearer")] * bool(s.get("bearer"))]} | {"HX_KEY"} & set(os.environ))


def switch(agent: str, on: bool, servers: dict[str, dict[str, Any]]) -> str:
    title, path = places()[agent]
    change: Callable[[str], str] = (lambda s: _toml(s, on, variables(servers))) if agent == "codex" else lambda s: _json(s, on, {"type": "stdio"} if agent == "claude" else {})
    try:
        old = path.read_text(encoding="utf-8") if path.is_file() else ""
        new = change(old)
    except (Alone, OSError, UnicodeDecodeError) as exc:
        return f"{title}: {path} is left alone, {exc}"
    if new != old:
        private = not path.exists() or path.stat().st_mode & 0o077 == 0
        if old:
            place.write(path.with_name(path.name + ".before-hx"), old, private)
        place.write(path.resolve(), new, private)
    return f"{title}: {'goes through the gateway' if on else 'does not use the gateway'}  ({path})"


def connected(agent: str) -> bool:
    try:
        text = places()[agent][1].read_text(encoding="utf-8")
        return BEGIN in text if agent == "codex" else "gateway" in json.loads(text)["mcpServers"]["hx"]["args"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def others(agent: str) -> list[str]:
    """Servers that this agent reaches without the gateway, as far as its own settings say. No rule holds for them"""
    try:
        text = places()[agent][1].read_text(encoding="utf-8")
        if agent == "codex":
            found = [a or b for a, b in re.findall(r"""^\s*\[\s*mcp_servers\s*\.\s*(?:"([^"]+)"|([\w-]+))\s*\]""", text, re.M)]
        else:
            d = json.loads(text)
            here = (d.get("projects") or {}).get(str(Path.cwd())) if isinstance(d.get("projects"), dict) else None
            found = [*(d.get("mcpServers") or {}), *((here or {}).get("mcpServers") or {})]
            if agent == "claude" and (Path.cwd() / ".mcp.json").is_file():
                found += json.loads((Path.cwd() / ".mcp.json").read_text(encoding="utf-8")).get("mcpServers") or {}
        return [n for n in dict.fromkeys(found) if n != "hx"]
    except (OSError, ValueError, AttributeError):
        return []


def used(agent: str) -> bool:
    return hook.used(agent)
