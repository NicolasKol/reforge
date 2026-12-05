"""Minimal scripted MCP client over stdio (newline-delimited JSON-RPC 2.0).

Used to drive `rea mcp` inside the container. There is no language model
here: the caller decides every tool call in code.
"""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time


class McpError(RuntimeError):
    pass


class McpStdio:
    def __init__(self, cmd: list[str], env: dict | None = None, stderr_path: str | None = None):
        self._stderr = open(stderr_path, "ab") if stderr_path else subprocess.DEVNULL
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self._stderr, env=env)
        self._q: queue.Queue = queue.Queue()
        self._id = 0
        self.server_notifications: list[dict] = []
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._q.put(json.loads(line))
            except json.JSONDecodeError:
                self._q.put({"_unparsed": line[:500].decode("utf-8", "replace")})
        self._q.put(None)

    def _send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def request(self, method: str, params: dict | None = None, timeout: float = 900.0) -> dict:
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise McpError(f"timeout waiting for {method}")
            try:
                msg = self._q.get(timeout=left)
            except queue.Empty:
                raise McpError(f"timeout waiting for {method}") from None
            if msg is None:
                raise McpError(f"server closed its output while waiting for {method}")
            if "_unparsed" in msg:
                raise McpError(f"non-JSON line on stdout: {msg['_unparsed']}")
            if msg.get("id") == rid and ("result" in msg or "error" in msg):
                if "error" in msg:
                    raise McpError(json.dumps(msg["error"])[:2000])
                return msg["result"]
            if "method" in msg and "id" in msg:
                # A request from the server (ping, roots/list, ...): answer minimally.
                if msg["method"] == "ping":
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                else:
                    self._send({"jsonrpc": "2.0", "id": msg["id"],
                                "error": {"code": -32601, "message": "not supported by this client"}})
            else:
                self.server_notifications.append(msg)

    def initialize(self) -> dict:
        res = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "reforge-tooleval", "version": "1"},
        }, timeout=120)
        self.notify("notifications/initialized")
        return res

    def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        while True:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout=120)
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools

    def call(self, name: str, arguments: dict, timeout: float = 900.0) -> dict:
        """Returns the raw tools/call result (content, structuredContent, isError)."""
        return self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)

    def close(self) -> int:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            rc = self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            rc = self.proc.wait()
        if self._stderr is not subprocess.DEVNULL:
            self._stderr.close()
        return rc


def payload(result: dict):
    """The tool's JSON payload: structuredContent if present, else the first text block parsed."""
    if "structuredContent" in result and result["structuredContent"] is not None:
        return result["structuredContent"]
    for block in result.get("content", []):
        if block.get("type") == "text":
            try:
                return json.loads(block["text"])
            except json.JSONDecodeError:
                return {"_text": block["text"]}
    return None
