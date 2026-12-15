import asyncio
from concurrent.futures import CancelledError as FutureCancelled
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import re
import socket
from threading import BoundedSemaphore
from time import perf_counter

from acumatica_contract import (
    CATALOG, CONTRACT_VERSION, MAX_CALL_SECONDS, MAX_MESSAGE, VERSION, OperationError,
    decode_json, envelope, json_bytes, validate_arguments,
)
from . import metrics, request_deadline
from .evidence import Evidence
from .response_size import fit


# Each failure points to a fallback that can verify the same target.
CLICK_FALLBACK = "read_visible, then press_control"
FALLBACKS = {
    "invoke_action": {"control_unavailable": CLICK_FALLBACK, "action_not_supported": CLICK_FALLBACK},
    "select_tab": {"control_unavailable": CLICK_FALLBACK},
    "set_field": {
        "control_unavailable": "read_visible, then set_field(visible_editor=true) for a unique textbox",
        "unsupported_editor": "read_visible, then set_field(visible_editor=true) for a unique textbox",
        "field_option_unresolved": "read_visible to inspect the available choices",
    },
    "set_grid_cell": {
        "unsupported_grid_editor": "read_grid, then set_grid_cell(editor_role=textbox) for a visible textbox",
        "grid_cell_unresolved": "read_grid or filter_grid to verify the exact row and column",
    },
    "select_lookup": {"lookup_key_unconfirmed": "open_lookup to read the rendered keys"},
}
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
STATUS_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
REQUESTS = logging.getLogger("acumatica_proxy.requests")


class Application:
    def __init__(self, operations, status, *, include_metrics=False, evidence=None):
        self.evidence = evidence if evidence is not None else Evidence()
        self.operations = operations
        self.status = status
        self.running = {}
        self.cancelled = {}
        self.include_metrics = include_metrics

    async def cancel(self, request_id):
        now = asyncio.get_running_loop().time()
        while self.cancelled and (next(iter(self.cancelled.values())) <= now or len(self.cancelled) >= 512):
            del self.cancelled[next(iter(self.cancelled))]
        self.cancelled.pop(request_id, None)
        self.cancelled[request_id] = now + MAX_CALL_SECONDS
        task = self.running.get(request_id)
        if task is not None:
            task.cancel()
        return envelope(cancelled=True)

    async def invoke(self, request_id, name, args, timeout):
        if self.cancelled.get(request_id, 0) > asyncio.get_running_loop().time():
            return envelope(request_id=request_id, error=OperationError(
                "cancelled", "The call was cancelled before dispatch.").details)
        if request_id in self.running:
            return envelope(request_id=request_id, error=OperationError(
                "duplicate_request", "This call is already active.").details)
        self.running[request_id] = asyncio.current_task()
        args = dict(args)
        max_bytes = args.pop("max_bytes", None)
        call = dict(args)
        sample = {"cdp_calls": 0, "cdp_wait_ms": 0, "version_probes": 0}
        collect_metrics = self.include_metrics or REQUESTS.isEnabledFor(logging.DEBUG)
        token = metrics.current.set(sample if collect_metrics else None)
        deadline = asyncio.get_running_loop().time() + timeout
        deadline_token = request_deadline.set(deadline)
        start = perf_counter()
        try:
            async with asyncio.timeout_at(deadline):
                result = await self.operations[name](**args)
            if name != "get_evidence":
                self.evidence.record(name, call, result, duration_ms=round((perf_counter() - start) * 1000, 3))
            if collect_metrics:
                metrics.elapsed("backend_ms", start)
                sample["result_bytes"] = len(json_bytes(result))
            if self.include_metrics:
                result = {**result, "metrics": {key: round(value, 3) for key, value in sample.items()}}
                if max_bytes:
                    result["metrics"]["result_bytes"] = max(max_bytes, sample["result_bytes"])
            if max_bytes:
                result, _ = fit(result, max_bytes)
                if self.include_metrics:
                    result["metrics"]["result_bytes"] = len(json_bytes({
                        key: value for key, value in result.items() if key != "metrics"
                    }))
            return envelope(request_id=request_id, result=result)
        except OperationError as error:
            details = error.details
            fallback = FALLBACKS.get(name, {}).get(details["code"])
            if fallback and not args.get("visible_editor") and not args.get("editor_role"):
                details = {**details, "fallback": fallback}
            duration = round((perf_counter() - start) * 1000, 3)
            if self.include_metrics:
                details = {**details, "metrics": {"backend_ms": duration, **{
                    key: round(sample[key], 3) for key in ("cdp_calls", "cdp_wait_ms")}}}
            self.evidence.record(name, call, details, duration_ms=duration)
            return envelope(request_id=request_id, error=details)
        except (TimeoutError, asyncio.CancelledError) as error:
            code = "timeout" if isinstance(error, TimeoutError) else "cancelled"
            details = OperationError(code, "The call ended before the operation returned.", "unknown").details
            duration = round((perf_counter() - start) * 1000, 3)
            if self.include_metrics:
                details["metrics"] = {"backend_ms": duration}
            self.evidence.record(name, call, details, duration_ms=duration)
            return envelope(request_id=request_id, error=details)
        finally:
            if REQUESTS.isEnabledFor(logging.DEBUG):
                REQUESTS.debug("request timings tool=%s id=%s cdp_calls=%d cdp_ms=%.1f ui_ms=%.1f",
                               name, request_id, sample["cdp_calls"], sample["cdp_wait_ms"],
                               sample.get("ui_wait_ms", 0))
            metrics.current.reset(token)
            request_deadline.reset(deadline_token)
            self.running.pop(request_id, None)

    async def get_status(self):
        return envelope(backend_version=VERSION, catalog=CATALOG, chrome=self.status())


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, token, app, loop):
        self.token = f"Bearer {token}".encode("ascii")
        self.app, self.loop = app, loop
        self.slots = BoundedSemaphore(32)
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.allow_reuse_address = False
        super().server_bind()

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()
        self.started_at = perf_counter()
        self.logged_call = None

    def log_message(self, *_args):
        pass

    def send_json(self, status, data):
        encoded = json_bytes(data)
        if len(encoded) > MAX_MESSAGE // 3:
            status = 200
            data = envelope(request_id=data.get("request_id"), error=OperationError(
                "response_limit", "The result exceeded the response size limit.", "unknown").details)
            encoded = json_bytes(data)
        self.log_response(status, data, len(encoded))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except OSError:
            pass

    def log_response(self, status, data, size):
        error = data.get("error", {})
        result = data.get("result", {})
        state = error.get("code") or result.get("state") or "ok"
        state = state if isinstance(state, str) and STATUS_CODE.fullmatch(state) else "unknown"
        if self.logged_call:
            name, request_id = self.logged_call
            outcome = error.get("outcome") or result.get("outcome")
            outcome = outcome if outcome in ("not_applied", "applied", "unknown") else "-"
            REQUESTS.info("request finished tool=%s id=%s status=%s outcome=%s http=%d elapsed_ms=%.1f",
                          name, request_id, state, outcome, status, (perf_counter() - self.started_at) * 1000)
            REQUESTS.debug("request response id=%s bytes=%d", request_id, size)
        elif status >= 400:
            REQUESTS.warning("request rejected status=%s http=%d", state, status)
        else:
            REQUESTS.debug("health or cancellation response status=%s http=%d", state, status)

    def fail(self, status, code, message, outcome="not_applied"):
        self.send_json(status, envelope(error=OperationError(code, message, outcome).details))

    def authenticate(self):
        supplied = self.headers.get("Authorization", "").encode("latin-1")
        if not hmac.compare_digest(supplied, self.server.token):
            self.fail(401, "backend_auth_failed", "Check that both processes use the same local token.")
            return False
        return True

    def execute(self, coroutine, timeout):
        future = asyncio.run_coroutine_threadsafe(coroutine, self.server.loop)
        try:
            result = future.result(timeout)
        except (TimeoutError, FutureCancelled):
            future.cancel()
            self.fail(504, "timeout", "The backend did not finish within the deadline.", "unknown")
        except Exception:
            self.fail(500, "backend_error", "The backend could not complete the request.", "unknown")
        else:
            self.send_json(200, result)

    def do_GET(self):
        if not self.authenticate():
            return
        if self.path == "/health":
            self.send_json(200, envelope(status="ok", backend_version=VERSION, catalog=CATALOG))
        elif self.path == "/status":
            self.execute(self.server.app.get_status(), 3)
        else:
            self.fail(404, "unknown_route", "Use /health, /status, or /invoke.")

    def do_POST(self):
        if not self.authenticate():
            return
        if self.path != "/invoke":
            self.fail(404, "unknown_route", "Use POST /invoke.")
            return
        length = self.headers.get("Content-Length", "")
        if (self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding")
                or not re.fullmatch(r"[0-9]{1,7}", length) or not 1 <= int(length) <= MAX_MESSAGE):
            self.fail(400, "invalid_body", "Use a bounded JSON request with a Content-Length.")
            return
        try:
            payload = decode_json(self.rfile.read(int(length)))
        except (ValueError, RecursionError, OSError):
            self.fail(400, "invalid_body", "The body must contain a JSON object.")
            return
        if (not isinstance(payload, dict) or type(payload.get("contract_version")) is not int
                or payload["contract_version"] != CONTRACT_VERSION):
            self.fail(400, "incompatible_backend", "Supply the supported contract_version.")
            return
        if "cancel_request_id" in payload:
            request_id = payload["cancel_request_id"]
            if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id):
                self.execute(self.server.app.cancel(request_id), 3)
            else:
                self.fail(400, "invalid_request_id", "Supply a valid cancellation request ID.")
            return
        request_id, timeout = payload.get("request_id"), payload.get("timeout_seconds")
        if (not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id)
                or type(timeout) is not int or not 1 <= timeout <= MAX_CALL_SECONDS):
            self.fail(400, "invalid_invoke", "Supply a request ID and a bounded timeout in seconds.")
            return
        name = payload.get("operation")
        try:
            args = validate_arguments(name, payload.get("arguments", {}))
        except OperationError as error:
            self.send_json(400, envelope(request_id=request_id, error=error.details))
            return
        self.logged_call = (name, request_id)
        REQUESTS.info("request started tool=%s id=%s", name, request_id)
        self.execute(self.server.app.invoke(request_id, name, args, timeout), timeout + 1)
