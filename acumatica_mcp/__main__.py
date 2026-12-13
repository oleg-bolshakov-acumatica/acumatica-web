import asyncio
import sys

from acumatica_contract import (
    MAX_MESSAGE, SERVICE, TOOLS, VERSION, OperationError, decode_json, json_bytes, validate_arguments,
)
from acumatica_contract.config import parse_config

from .backend import BackendClient


LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODERN_VERSION = "2026-07-28"
PROTOCOL_KEY = "io.modelcontextprotocol/protocolVersion"
SERVER = {"name": SERVICE, "version": VERSION}


class Facade:
    def __init__(self, backend):
        self.backend = backend
        self.legacy_version = None
        self.pending = {}

    @staticmethod
    def send(message):
        data = json_bytes(message)
        if len(data) > MAX_MESSAGE:
            data = json_bytes({"jsonrpc": "2.0", "id": message.get("id"), "error": {
                "code": -32603, "message": "Response exceeds the stdio size limit.",
            }})
        sys.stdout.buffer.write(data + b"\n")
        sys.stdout.buffer.flush()

    def reply(self, request_id, result):
        self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def error(self, request_id, code, message, **data):
        error = {"code": code, "message": message}
        if data:
            error["data"] = data
        self.send({"jsonrpc": "2.0", "id": request_id, "error": error})

    async def call(self, request_id, params, version):
        try:
            args = validate_arguments(params.get("name"), params.get("arguments", {}))
            result = await self.backend.invoke(params["name"], args)
            failed = False
        except asyncio.CancelledError:
            return
        except OperationError as error:
            result, failed = {"error": error.details}, True
        except (OSError, ValueError, KeyError):
            result, failed = {"error": {"code": "invalid_backend_response", "outcome": "unknown",
                                        "message": "Check the backend configuration and status."}}, True
        response = {"isError": failed, "content": [{"type": "text", "text": json_bytes(result).decode()}]}
        if version >= "2025-06-18":
            response["structuredContent"] = result
        if version == MODERN_VERSION:
            response["resultType"] = "complete"
        self.reply(request_id, response)

    def receive(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.error(None, -32600, "Invalid JSON-RPC request.")
            return
        request_id = message.get("id")
        notification = "id" not in message
        method, params = message.get("method"), message.get("params", {})
        if (not isinstance(method, str) or not isinstance(params, dict)
                or (not notification and type(request_id) not in (str, int))):
            if not notification:
                self.error(None, -32600, "Invalid JSON-RPC request.")
            return
        meta = params.get("_meta")
        declared = meta.get(PROTOCOL_KEY) if isinstance(meta, dict) else None
        if notification:
            if method == "notifications/cancelled":
                target = params.get("requestId")
                if type(target) in (str, int) and target in self.pending:
                    self.pending[target].cancel()
            return
        if request_id in self.pending:
            self.error(request_id, -32600, "Request ID is already in use.")
            return
        if declared is not None and declared != MODERN_VERSION:
            self.error(request_id, -32022, "Unsupported protocol version.",
                       supported=[MODERN_VERSION, *LEGACY_VERSIONS])
            return
        if method == "initialize" and declared is None:
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                self.error(request_id, -32602, "Supply the requested protocolVersion.")
                return
            self.legacy_version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
            print(f"MCP requested {requested!r}, negotiated {self.legacy_version}", file=sys.stderr)
            self.reply(request_id, {"protocolVersion": self.legacy_version, "serverInfo": SERVER,
                                    "capabilities": {"tools": {}}})
            return
        version = declared or self.legacy_version
        if method == "ping":
            self.reply(request_id, {})
        elif method == "server/discover":
            self.reply(request_id, {"resultType": "complete", "supportedVersions": [MODERN_VERSION],
                                    "capabilities": {"tools": {}}, "ttlMs": 0, "cacheScope": "private",
                                    "_meta": {"io.modelcontextprotocol/serverInfo": SERVER}})
        elif version is None:
            self.error(request_id, -32000, "Initialize or supply the protocol metadata.")
        elif method == "tools/list":
            result = {"tools": list(TOOLS.values())}
            if version == MODERN_VERSION:
                result.update(resultType="complete", ttlMs=0, cacheScope="private")
            self.reply(request_id, result)
        elif method == "tools/call" and len(self.pending) < 16:
            task = asyncio.create_task(self.call(request_id, params, version))
            self.pending[request_id] = task
            task.add_done_callback(lambda _: self.pending.pop(request_id, None))
        elif method == "tools/call":
            self.error(request_id, -32000, "Too many concurrent requests.")
        else:
            self.error(request_id, -32601, "Method not found.")

    async def run(self):
        try:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline, MAX_MESSAGE + 1):
                if len(line) > MAX_MESSAGE:
                    self.error(None, -32700, "Input line exceeds the stdio size limit.")
                    if not line.endswith(b"\n"):
                        while line and not line.endswith(b"\n"):
                            line = await asyncio.to_thread(sys.stdin.buffer.readline, MAX_MESSAGE + 1)
                    continue
                try:
                    message = decode_json(line)
                except (ValueError, RecursionError):
                    self.error(None, -32700, "Invalid JSON input.")
                else:
                    self.receive(message)
        finally:
            tasks = list(self.pending.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    config_path = parse_config("Run the Acumatica Site MCP stdio facade.")
    try:
        asyncio.run(Facade(BackendClient(config_path)).run())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
