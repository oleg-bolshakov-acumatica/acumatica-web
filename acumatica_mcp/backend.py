import asyncio
import http.client
from threading import Event
from uuid import uuid4

from acumatica_contract import (
    CATALOG, CONTRACT_VERSION, MAX_MESSAGE, SERVICE, VERSION, OperationError, decode_json, json_bytes,
)
from acumatica_contract.config import Config


class BackendClient:
    def __init__(self, path):
        self.path = path

    def request(self, config, method, path, body=None, timeout=3):
        try:
            token = config.token()
        except ValueError as error:
            raise OperationError("invalid_config", str(error)) from error
        connection = http.client.HTTPConnection("127.0.0.1", config.port, timeout=timeout)
        try:
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            encoded = None
            if body is not None:
                encoded = json_bytes(body)
                headers["Content-Type"] = "application/json"
            connection.request(method, path, encoded, headers)
            response = connection.getresponse()
            payload = response.read(MAX_MESSAGE + 1)
            if len(payload) > MAX_MESSAGE:
                raise ValueError("Oversized response.")
            data = decode_json(payload)
        except (OSError, http.client.HTTPException) as error:
            code = "backend_timeout" if isinstance(error, TimeoutError) else "backend_unavailable"
            outcome = "unknown" if method == "POST" else "not_applied"
            raise OperationError(code, "Check the standalone backend and its loopback connection.",
                                 outcome) from error
        except (ValueError, RecursionError) as error:
            raise OperationError("incompatible_backend", "Check the token and service on the configured port.",
                                 "unknown" if method == "POST" else "not_applied") from error
        finally:
            connection.close()
        if (not isinstance(data, dict) or data.get("service") != SERVICE
                or data.get("contract_version") != CONTRACT_VERSION):
            raise OperationError("incompatible_backend", "The service on this port uses a different contract.",
                                 "unknown" if method == "POST" else "not_applied")
        problem = data.get("error")
        if isinstance(problem, dict):
            raise OperationError.from_details(problem)
        if response.status != 200:
            raise OperationError("backend_http_error", f"Backend returned HTTP {response.status}.")
        return data

    def config(self, *, validate_token=True):
        try:
            config = Config(self.path)
            shared = config.data.get("backend_config")
            if shared is not None:
                if not isinstance(shared, str) or not shared:
                    raise ValueError("backend_config must point to a local backend configuration file.")
                config = Config(config.local_path(shared))
            if validate_token:
                config.token()
            return config
        except ValueError as error:
            raise OperationError("invalid_config", str(error)) from error

    def check_health(self, config):
        health = self.request(config, "GET", "/health")
        if health.get("catalog") != CATALOG:
            raise OperationError(
                "contract_mismatch",
                f"This MCP server (facade {VERSION}) and the running backend ({health.get('backend_version')}) publish "
                "different tools. Reconnect the MCP server (for example with /mcp in Claude Code) or restart the agent "
                "so it loads the current tool list.")
        return health

    def _invoke(self, config, request_id, name, args, cancelled):
        self.check_health(config)
        if cancelled.is_set():
            return None
        body = {"contract_version": CONTRACT_VERSION, "request_id": request_id, "operation": name,
                "arguments": args, "timeout_seconds": config.timeout}
        result = self.request(config, "POST", "/invoke", body, config.timeout + 2)
        if result.get("request_id") != request_id or not isinstance(result.get("result"), dict):
            raise OperationError("invalid_backend_response", "The response did not match the call.", "unknown")
        return result["result"]

    async def invoke(self, name, args):
        config = self.config()
        request_id = uuid4().hex
        cancelled = Event()
        try:
            return await asyncio.to_thread(self._invoke, config, request_id, name, args, cancelled)
        except asyncio.CancelledError:
            cancelled.set()
            try:
                await asyncio.to_thread(self.request, config, "POST", "/invoke", {
                    "contract_version": CONTRACT_VERSION, "cancel_request_id": request_id,
                })
            except (OperationError, ValueError):
                pass
            raise
