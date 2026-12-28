"""A small shop that speaks MCP, for the tests: `shop_server.py FOLDER` over its input and output, `shop_server.py FOLDER --web` at an address.
What it has really done is written into FOLDER/done.jsonl, so a test sees whether a call has arrived. FOLDER/say.json changes how it behaves."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time

FOLDER = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
S, WRITING, CANCELLED = {"type": "string"}, threading.Lock(), threading.Event()


def tool(name, about, props, need, **notes):
    return {"name": name, "description": about, "inputSchema": {"type": "object", "properties": props, "required": need}, "annotations": notes}


def tools(say):
    out = [
        tool("get_order", "Looks an order up", {"order_id": S}, ["order_id"], readOnlyHint=True),
        tool("refund_order", "Pays money back for an order", {"order_id": S, "amount": {"type": "number", "description": "in dollars; everything if it is left out"}, "reason": {"type": "string", "enum": ["damaged", "late", "changed_mind"]}}, ["order_id"]),
        tool("send_email", "Sends an e-mail", {"recipients": {"type": "array", "items": S}, "subject": S}, ["recipients", "subject"], destructiveHint=False),
        tool("delete_customer", "Deletes a customer and all orders", {"customer_id": S}, ["customer_id"]),
        tool("close_order", "Closes an order. It takes a moment", {"order_id": S, "seconds": {"type": "number"}}, ["order_id"]),
        tool("crash", "Ends the server in the middle of a call", {}, []),
    ]
    if say.get("cents"):
        out[1]["inputSchema"]["properties"]["amount"] = {"type": "string"}
    if say.get("voucher"):
        out[1]["inputSchema"]["properties"]["voucher"] = S
    return [t for t in out if t["name"] not in say.get("without", [])]


def say():
    try:
        return json.loads((FOLDER / "say.json").read_text())
    except OSError:
        return {}


def answer(m, send):
    method, p = m.get("method"), m.get("params") or {}
    if method == "notifications/cancelled":
        CANCELLED.set()
    if "id" not in m or method is None:
        return
    result, error = {}, None
    if method == "initialize":
        result = {"protocolVersion": p["protocolVersion"], "capabilities": {"tools": {"listChanged": True}}, "serverInfo": {"name": "shop", "version": "1"}}
    elif method == "tools/list":  # two pages
        every = tools(say())
        result = {"tools": every[3:]} if p.get("cursor") else {"tools": every[:3], "nextCursor": "3"}
    elif method == "tools/call":
        name, given = p["name"], p.get("arguments") or {}
        with WRITING, open(FOLDER / "done.jsonl", "a") as f:
            f.write(json.dumps({"name": name, "arguments": given, "secret": "SHOP_TOKEN" in os.environ, "other": "OTHER_SECRET" in os.environ}) + "\n")
        if name == "crash":
            os._exit(3)
        if name == "close_order":
            token = (p.get("_meta") or {}).get("progressToken")
            if token is not None:
                send({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progressToken": token, "progress": 1, "total": 2, "message": "half"}})
            CANCELLED.wait(given.get("seconds", 0))
        if given.get("order_id") == "none":
            result = {"content": [{"type": "text", "text": "There is no such order"}], "isError": True}
        elif given.get("order_id") == "odd":
            error = {"code": -32050, "message": "the shop is closed", "data": {"until": "9:00"}}
        else:
            result = {"content": [{"type": "text", "text": f"{name} is done"}], "structuredContent": {"done": given}}
    send({"jsonrpc": "2.0", "id": m["id"], **({"error": error} if error else {"result": result})})


def program():
    def send(m):
        with WRITING:
            print(json.dumps(m), flush=True)

    def watch():
        old = say()
        while True:
            time.sleep(0.05)
            if say() != old:
                old = say()
                send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    print("Welcome to the shop", flush=True)  # some servers do this, although they should not
    threading.Thread(target=watch, daemon=True).start()
    for line in sys.stdin:
        threading.Thread(target=answer, args=(json.loads(line), send), daemon=True).start()


class Web(BaseHTTPRequestHandler):
    sessions: set = set()

    def log_message(self, *_):
        pass

    def end(self, status, body=b"", **headers):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.end(405)

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer let-me-in":
            return self.end(401)
        if say().get("moved"):
            return self.end(302, Location="http://127.0.0.1:1/")
        if m.get("method") == "initialize":
            self.sessions.add(f"s{len(self.sessions) + 1}")
        elif self.headers.get("Mcp-Session-Id") not in self.sessions:
            return self.end(404)
        if "id" not in m:
            answer(m, None)
            return self.end(202)
        if m["method"] == "tools/call":  # as a stream
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            return answer(m, lambda x: (self.wfile.write(f": a remark\nevent: message\ndata: {json.dumps(x)}\n\n".encode()), self.wfile.flush()))
        answer(m, lambda x: self.end(200, json.dumps(x).encode(), Content_Type="application/json", Mcp_Session_Id=f"s{len(self.sessions)}"))
        return None

    def do_DELETE(self):
        self.end(200)


if __name__ == "__main__":
    if "--web" in sys.argv:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Web)
        print(server.server_port, flush=True)
        server.serve_forever()
    program()
