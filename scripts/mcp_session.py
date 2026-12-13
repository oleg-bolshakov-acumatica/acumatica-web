from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread

from acumatica_contract import OperationError, decode_json, json_bytes


ROOT = Path(__file__).resolve().parents[1]


class StdioSession:
    def __init__(self, path, timeout=50):
        self.path, self.timeout = path.resolve(), timeout
        self.message_id = 0
        self.replies = Queue()

    def __enter__(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "acumatica_mcp", "--config", str(self.path)],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        self.reader = Thread(target=self.read_replies, daemon=True)
        self.reader.start()
        try:
            response = self.request("initialize", {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "acumatica-smoke", "version": "1"},
            }, timeout=5)
            self.revision = response["protocolVersion"]
            self.send({"method": "notifications/initialized"})
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=3)
        self.process.stdout.close()

    def read_replies(self):
        try:
            for line in self.process.stdout:
                self.replies.put(decode_json(line))
        finally:
            self.replies.put(None)

    def send(self, message):
        self.process.stdin.write(json_bytes({"jsonrpc": "2.0", **message}) + b"\n")
        self.process.stdin.flush()

    def request(self, method, params=None, *, timeout=None):
        self.message_id += 1
        self.send({"id": self.message_id, "method": method, "params": params or {}})
        try:
            reply = self.replies.get(timeout=timeout or self.timeout)
        except Empty as error:
            self.send({"method": "notifications/cancelled", "params": {"requestId": self.message_id}})
            raise OperationError("facade_timeout", f"The facade did not finish {method}.", "unknown") from error
        if not isinstance(reply, dict) or reply.get("id") != self.message_id:
            raise OperationError("facade_disconnected", "The facade did not return the expected response.", "unknown")
        if "error" in reply:
            raise OperationError("mcp_error", reply["error"]["message"], "unknown")
        return reply["result"]

    def tool(self, name, **arguments):
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        data = result["structuredContent"]
        if result.get("isError"):
            error = data["error"]
            raise OperationError(error["code"], error["message"], error["outcome"])
        return data
