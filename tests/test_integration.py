import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import tomllib
from types import SimpleNamespace
import unittest

from acumatica_contract import CATALOG, OperationError, TOOLS, decode_json, envelope, json_bytes
from acumatica_contract.config import Config
from acumatica_mcp.backend import BackendClient
from acumatica_proxy.browser import Browser, debug_endpoint
from scripts.mcp_session import StdioSession
from scripts.project_smoke import create_project
from tests.test_cdp import frame, read_client_frame, upgrade


ROOT = Path(__file__).resolve().parents[1]
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {}}


class FixtureSite(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/Demo/entity":
            self.server.entity_calls.append((self.headers.get("Accept"), bool(self.headers.get("Cookie"))))
            content_type = "application/json"
            body = json_bytes({"version": {"acumaticaBuildVersion": "25.201.0050",
                                           "databaseVersion": "25.201.0042"}})
        elif self.path.startswith("/Demo/Main?ScreenID=ShowWiki&pageid=story"):
            content_type = "text/html"
            body = b'<iframe id="main" src="/Demo/Wiki/ShowWiki.aspx?PageID=story"></iframe>'
        elif self.path.startswith("/Demo/Main?ScreenId=AA100001&FixtureShell="):
            content_type = "text/html"
            body = (ROOT / "tests" / "fixtures" / "modern-shell.html").read_bytes()
        elif self.path.startswith("/Demo/Main"):
            content_type = "text/html"
            body = (ROOT / "tests" / "fixtures" / "modern-project.html").read_bytes()
        elif self.path == "/Demo/Scripts/Trace/index.html":
            content_type = "text/html"
            body = (ROOT / "tests" / "fixtures" / "trace.html").read_bytes()
        elif self.path.startswith("/Demo/Help?"):
            content_type = "text/html"
            body = (b'<iframe id="help" src="/Demo/Wiki/Loading.aspx"></iframe>'
                    b'<script>setTimeout(() => {document.getElementById("help").src = '
                    b'"/Demo/Wiki/ShowWiki.aspx?PageID=guide";}, 350);</script>')
        elif self.path == "/Demo/Wiki/Loading.aspx":
            content_type = "text/html"
            body = b"<title>Loading</title><p>Loading article.</p>"
        elif self.path == "/Demo/Wiki/ShowWiki.aspx?PageID=story":
            content_type = "text/html"
            body = b"<article><h1>Project workflow</h1><p>Verify the workflow state.</p></article>"
        elif self.path.startswith("/Demo/Wiki/ShowWiki.aspx"):
            content_type = "text/html"
            body = b"<article><h1>Project guide</h1><p>Use your project's billing settings.</p></article>"
        elif self.path == "/Demo/Frames/Login.aspx?FixtureTenant=1":
            content_type = "text/html"
            body = (b"<title>Acumatica</title><form method='post'>"
                    b"<input id='txtUser' name='username'><input id='txtPass' name='password' type='password'>"
                    b"<select id='cmbCompany' name='tenant'><option value='A'>Tenant Alpha</option>"
                    b"<option value='B'>Tenant Beta</option></select><button id='btnLogin'>Sign In</button></form>")
        else:
            content_type = "text/html"
            body = (b"<title>Acumatica</title><form><input id='txtUser'>"
                    b"<input id='txtPass' type='password'></form>")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if content_type == "text/html":
            self.send_header("Set-Cookie", "fixture=sample; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(min(4096, int(self.headers.get("Content-Length", 0))))
        if self.path == "/Demo/Frames/Login.aspx?FixtureTenant=1" and body == (
                b"username=admin&password=fixture-password&tenant=B"):
            self.send_response(303)
            self.send_header("Location", "/Demo/Main?ScreenId=PM301000&FixtureTenant=B")
            self.end_headers()
        else:
            self.send_error(400)


class ProcessTests(unittest.TestCase):
    def setUp(self):
        local = ROOT / ".local"
        local.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="test-", dir=local.resolve(), ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        with socket.socket() as connection:
            connection.bind(("127.0.0.1", 0))
            port = connection.getsockname()[1]
        (self.directory / "token").write_text(secrets.token_urlsafe(32), encoding="ascii")
        self.settings = {"port": port, "token_file": "token", "managed_profile": "chrome",
                         "request_timeout_seconds": 15, "discover_standard_chrome": False, "request_log": "off"}
        self.config_path = self.directory / "config.json"
        self.save_settings()
        self.client = BackendClient(self.config_path)

    def save_settings(self):
        self.config_path.write_text(json.dumps(self.settings), encoding="utf-8")

    def spawn(self, module, *, cwd=ROOT, registration=None):
        command = [sys.executable, "-m", module, "--config", str(self.config_path)]
        env = os.environ.copy()
        if registration:
            command = [sys.executable, *registration["args"]]
            env.update(registration.get("env", {}))
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.stdin and not process.stdin.closed:
            process.stdin.close()
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream:
                stream.close()

    def backend(self):
        process = self.spawn("acumatica_proxy")
        config = Config(self.config_path)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and process.poll() is None:
            try:
                return process, self.client.request(config, "GET", "/health")
            except OperationError:
                time.sleep(0.1)
        detail = process.stderr.read().decode(errors="replace") if process.poll() is not None else "timed out"
        self.fail(f"Backend did not start: {detail}")

    def facade(self, **options):
        process = self.spawn("acumatica_mcp", **options)
        replies = Queue()

        def read():
            try:
                for line in process.stdout:
                    replies.put(decode_json(line))
            except (OSError, ValueError):
                pass

        Thread(target=read, daemon=True).start()
        sequence = 0

        def call(method, params=None):
            nonlocal sequence
            sequence += 1
            process.stdin.write(json_bytes({"jsonrpc": "2.0", "id": sequence,
                                            "method": method, "params": params or {}}) + b"\n")
            process.stdin.flush()
            message = replies.get(timeout=21)
            self.assertEqual(message["id"], sequence)
            return message

        return call

    @staticmethod
    def tool(facade, name, arguments=None, *, modern=False):
        params = {"name": name, "arguments": arguments or {}}
        if modern:
            params["_meta"] = MODERN
        return facade("tools/call", params)["result"]["structuredContent"]

    def test_discovery_and_recovery_with_same_facade(self):
        facade = self.facade()
        initialize = facade("initialize", {"protocolVersion": "2025-11-25"})["result"]
        self.assertEqual(initialize["protocolVersion"], "2025-11-25")
        self.assertEqual([tool["name"] for tool in facade("tools/list")["result"]["tools"]],
                         list(TOOLS))
        self.assertEqual(self.tool(facade, "list_sites")["error"]["code"], "backend_unavailable")
        backend, health = self.backend()
        self.assertEqual(health["status"], "ok")
        self.assertIn("sites", self.tool(facade, "list_sites"))
        backend.terminate()
        backend.wait(timeout=5)
        self.assertEqual(self.tool(facade, "list_sites")["error"]["code"], "backend_unavailable")
        self.backend()
        self.assertIn("chrome", self.tool(facade, "list_sites"))

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell is required")
    def test_two_workspace_registrations_share_one_backend(self):
        facades = {}
        for client in ("claude", "codex"):
            workspace = self.directory / client
            workspace.mkdir()
            powershell = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(ROOT / "deploy" / "Install-Workspace.ps1"), "-Workspace", str(workspace), "-Client", client]
            installed = subprocess.run([*powershell, "-SharedBackendConfig", str(self.config_path)],
                                       capture_output=True, timeout=30)
            self.assertEqual(installed.returncode, 0, installed.stderr.decode(errors="replace"))
            if client == "codex":
                registries = tomllib.loads((workspace / ".codex/config.toml").read_text())["mcp_servers"]
            else:
                registries = json.loads((workspace / ".mcp.json").read_text())["mcpServers"]
            registration = registries["acumatica-site-mcp"]
            self.assertIn("web-proxy/.local/facade.json", registration["args"])
            descriptor = workspace / "web-proxy/.local/facade.json"
            target = Path(json.loads(descriptor.read_text())["backend_config"])
            self.assertFalse(target.is_absolute())
            self.assertEqual((descriptor.parent / target).resolve(), self.config_path.resolve())
            self.assertFalse((workspace / "web-proxy/.local/backend.token").exists())
            facade = self.facade(cwd=workspace, registration=registration)
            if client == "claude":
                facade("initialize", {"protocolVersion": "2025-11-25"})
                catalog = facade("tools/list")["result"]["tools"]
            else:
                catalog = facade("tools/list", {"_meta": MODERN})["result"]["tools"]
            self.assertEqual(catalog, list(TOOLS.values()))
            self.assertEqual(self.tool(facade, "list_sites", modern=client == "codex")["error"]["code"],
                             "backend_unavailable")
            facades[client] = facade
        self.backend()
        for client, facade in facades.items():
            self.assertIn("sites", self.tool(facade, "list_sites", modern=client == "codex"))

    def test_request_console_uses_only_request_metadata(self):
        self.settings["request_log"] = "normal"
        self.save_settings()
        process, _ = self.backend()
        facade = self.facade()
        facade("initialize", {"protocolVersion": "2025-11-25"})
        response = self.tool(facade, "open_site", {"url": "https://user:fixture-secret@example.test/"})
        self.assertEqual(response["error"]["code"], "invalid_url")
        process.terminate()
        process.wait(timeout=5)
        logs = process.stderr.read().decode()
        self.assertRegex(logs, r"request started tool=open_site id=[0-9a-f]{32}")
        self.assertIn("status=invalid_url outcome=not_applied", logs)
        self.assertNotIn("fixture-secret", logs)
        self.assertNotIn("example.test", logs)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell is required")
    def test_workspace_smoke_checks_use_registered_facade_and_local_backend_configs(self):
        workspace = self.directory / "codex"
        workspace.mkdir()
        powershell = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
        installed = subprocess.run([*powershell, str(ROOT / "deploy/Install-Workspace.ps1"),
                                    "-Workspace", str(workspace), "-Client", "codex",
                                    "-BackendPort", str(self.settings["port"])],
                                   capture_output=True, timeout=30)
        self.assertEqual(installed.returncode, 0, installed.stderr.decode(errors="replace"))
        local = workspace / "web-proxy/.local"
        actual = local / "config.json"
        token = (self.directory / "token").read_text(encoding="ascii")
        (local / "backend.token").write_text(token, encoding="ascii")
        wrong_token = secrets.token_urlsafe(32)
        (local / "wrong.token").write_text(wrong_token, encoding="ascii")
        wrong = local / "wrong.json"
        wrong.write_text(json.dumps({**self.settings, "token_file": "wrong.token"}), encoding="utf-8")
        descriptor = local / "facade.json"
        descriptor.write_text(json.dumps({"backend_config": wrong.name}), encoding="utf-8")
        check = workspace / "web-mcp/scripts/Check-WebMcp.ps1"
        registration = workspace / ".codex/config.toml"

        def smoke(script, *args):
            result = subprocess.run([*powershell, str(script), *args], cwd=self.directory,
                                    capture_output=True, text=True, timeout=25)
            self.assertNotIn(token, result.stdout + result.stderr)
            self.assertNotIn(wrong_token, result.stdout + result.stderr)
            return result

        def target(result):
            return json.loads(result.stdout.splitlines()[0])

        offline = smoke(check)
        self.assertEqual(offline.returncode, 0, offline.stderr)
        self.assertEqual(Path(target(offline)["selected_config"]), actual)
        unavailable = smoke(check, "-Invoke")
        self.assertNotEqual(unavailable.returncode, 0)
        self.assertIn("[backend_unavailable]", unavailable.stderr)
        self.backend()
        online = smoke(check, "-Invoke")
        self.assertEqual(online.returncode, 0, online.stderr)
        self.assertEqual(target(online)["endpoint"], f"127.0.0.1:{self.settings['port']}")
        source = registration.read_text(encoding="utf-8")
        registration.write_text(source.replace(".local/config.json", ".local/facade.json"), encoding="utf-8")
        rejected = smoke(check, "-Invoke")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("[backend_auth_failed]", rejected.stderr)
        self.assertEqual(Path(target(rejected)["backend_config"]), wrong)
        owner = smoke(workspace / "web-proxy/scripts/Smoke-Test-WebProxy.ps1")
        self.assertEqual(owner.returncode, 0, owner.stderr)
        self.assertEqual(Path(target(owner)["backend_config"]), actual)
        descriptor.write_text(json.dumps({"backend_config": actual.name}), encoding="utf-8")
        recovered = smoke(check, "-Invoke")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(Path(target(recovered)["backend_config"]), actual)

    def test_modern_protocol_and_backend_authentication(self):
        self.backend()
        facade = self.facade()
        discovered = facade("server/discover", {"_meta": MODERN})["result"]
        self.assertEqual(discovered["supportedVersions"], ["2026-07-28"])
        self.assertEqual(facade("tools/list", {"_meta": MODERN})["result"]["resultType"], "complete")
        self.assertIn("sites", self.tool(facade, "list_sites", modern=True))
        bad = {"io.modelcontextprotocol/protocolVersion": "2100-01-01"}
        self.assertEqual(facade("tools/list", {"_meta": bad})["error"]["code"], -32022)
        (self.directory / "token").write_text(secrets.token_urlsafe(32), encoding="ascii")
        self.assertEqual(self.tool(facade, "list_sites", modern=True)["error"]["code"], "backend_auth_failed")

    def test_scoped_backend_errors_are_forwarded_in_both_protocols(self):
        examples = (
            {"code": "control_unavailable", "fallback": "read_visible, then press_control"},
            {"code": "ambiguous_control", "candidates": [{"name": "Apply", "container": "RightPanel"}]},
            {"code": "manual_dialog", "dialog_detail": {"message": "Continue?", "actions": [{"name": "Cancel"}]}},
        )
        pending = iter(examples * 2)

        class FixtureBackend(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_envelope(self, **data):
                body = json_bytes(envelope(**data))
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.send_envelope(catalog=CATALOG)

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_envelope(error={"message": "Fixture state", "outcome": "not_applied", **next(pending)})

        backend = ThreadingHTTPServer(("127.0.0.1", self.settings["port"]), FixtureBackend)
        self.addCleanup(backend.server_close)
        Thread(target=backend.serve_forever, daemon=True).start()
        self.addCleanup(backend.shutdown)
        facade = self.facade()
        facade("initialize", {"protocolVersion": "2025-11-25"})
        for modern in (False, True):
            for expected in examples:
                error = self.tool(facade, "list_sites", modern=modern)["error"]
                self.assertEqual({key: error[key] for key in expected}, expected)

    def test_site_flow_over_local_cdp(self):
        profile = self.directory / "fixture-profile"
        profile.mkdir()
        base = "http://example.test:30257/Demo/"
        url = base + "Frames/Login.aspx?ReturnUrl=%2f"
        targets = {"seed": url, "unrelated": "https://example.net/"}
        commands = Queue()
        controllers = Queue()
        entity_calls = []

        async def handler(reader, writer):
            try:
                await upgrade(reader, writer)
                while True:
                    _, data = await read_client_frame(reader)
                    command = decode_json(data)
                    method, params = command["method"], command["params"]
                    session = command.get("sessionId")
                    commands.put((method, session))
                    result = {}
                    if method == "Target.getTargets":
                        result = {"targetInfos": [{"type": "page", "targetId": key, "url": address}
                                                  for key, address in targets.items()]}
                    elif method == "Target.createTarget":
                        targets["new"] = params["url"]
                        result = {"targetId": "new"}
                    elif method == "Target.attachToTarget":
                        result = {"sessionId": params["targetId"]}
                    elif method == "Page.getFrameTree":
                        result = {"frameTree": {"frame": {"id": session, "securityOrigin": "http://example.test:30257"}}}
                    elif method == "Page.createIsolatedWorld":
                        result = {"executionContextId": 10}
                    elif method == "Runtime.evaluate":
                        expression = params["expression"]
                        if 'credentials: "omit"' in expression:
                            entity_calls.append(expression)
                            value = {"version": {"acumaticaBuildVersion": "25.201.0050",
                                                 "databaseVersion": "25.201.0042"}}
                        else:
                            value = {"url": targets[session], "product": True, "login_state": "login_required"}
                        result = {"result": {"value": value}}
                    response = {"id": command["id"], "result": result}
                    if session is not None:
                        response["sessionId"] = session
                    writer.write(frame(0x81, json_bytes(response)))
                    await writer.drain()
            except (asyncio.IncompleteReadError, OSError):
                pass
            finally:
                writer.close()

        async def serve():
            stop = asyncio.Event()
            async with await asyncio.start_server(handler, "127.0.0.1", 0) as listener:
                port = listener.sockets[0].getsockname()[1]
                controllers.put((port, asyncio.get_running_loop(), stop))
                await stop.wait()

        thread = Thread(target=lambda: asyncio.run(serve()), daemon=True)
        thread.start()
        port, loop, stop = controllers.get(timeout=5)

        def finish():
            loop.call_soon_threadsafe(stop.set)
            thread.join(timeout=5)

        self.addCleanup(finish)
        (profile / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/mock\n", encoding="ascii")
        self.settings["chrome_data_dirs"] = [str(profile)]
        self.save_settings()
        self.backend()
        facade = self.facade()
        facade("initialize", {"protocolVersion": "2025-11-25"})
        first = self.tool(facade, "list_sites")
        self.assertEqual([site["base_url"] for site in first["sites"]], [base])
        first_commands = list(commands.queue)
        self.tool(facade, "list_sites")
        self.assertEqual(list(commands.queue)[len(first_commands):], [("Target.getTargets", None)])
        self.assertNotIn(("Page.getFrameTree", "unrelated"), first_commands)
        opened = self.tool(facade, "open_site", {"url": url})
        args = {"tab_id": opened["tab_id"]}
        self.assertEqual(opened["base_url"], base)
        version = self.tool(facade, "get_site_info", args)
        self.assertEqual(version["application_build"]["value"], "25.201.0050")
        self.assertEqual(version["database_version"]["value"], "25.201.0042")
        self.assertEqual(self.tool(facade, "get_site_info", args, modern=True), version)
        self.assertEqual(len(entity_calls), 1)
        self.assertIn(base, entity_calls[0])
        self.tool(facade, "get_site_info", {**args, "refresh": True})
        self.assertEqual(len(entity_calls), 2)
        del targets["new"]
        self.tool(facade, "list_sites")
        self.assertEqual(self.tool(facade, "get_site_info", args)["error"]["code"], "stale_tab")

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_site_and_versions(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        site.entity_calls = []
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, base + "Frames/Login.aspx?ReturnUrl=%2f")
        self.backend()
        facade = self.facade()
        facade("initialize", {"protocolVersion": "2025-11-25"})
        found = self.tool(facade, "list_sites")
        self.assertIn(base, [item["base_url"] for item in found.get("sites", [])], found)
        opened = self.tool(facade, "open_site", {"url": base + "Frames/Login.aspx?ReturnUrl=%2f"})
        self.assertEqual(opened.get("base_url"), base, opened)
        args = {"tab_id": opened["tab_id"]}
        result = self.tool(facade, "get_site_info", args)
        self.assertEqual(result["application_build"]["value"], "25.201.0050", result)
        self.assertEqual(result["database_version"]["value"], "25.201.0042", result)
        self.assertEqual(self.tool(facade, "get_site_info", args), result)
        self.tool(facade, "get_site_info", {**args, "refresh": True})
        self.assertEqual(site.entity_calls, [("application/json", False)] * 2)

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_project_from_template(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        site.entity_calls = []
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, base + "Main?ScreenId=PM301000")
        self.backend()
        with StdioSession(self.config_path) as facade:
            args = SimpleNamespace(base_url=base, tenant="Demo", tab_id=None, profile=None, project_id="MCP0001",
                                   customer=None, template="TRAINING", description="Browser fixture from template")
            result = create_project(facade, args)
            self.assertEqual(result["state"], "verified")
            self.assertEqual(result["template"], "TRAINING")
            self.assertEqual(result["record"]["key"], {"Project.ContractCD": "MCP0001"})
            opened = facade.tool("open_site", url=base + "Main?ScreenId=PM301000&FixtureAutomaticID=1&FixtureSearchOnInput=1")
            args.tab_id = opened["tab_id"]
            args.project_id = None
            generated = create_project(facade, args)
            self.assertEqual(generated["record"]["key"], {"Project.ContractCD": "PR0001"})

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_standard_controls(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        site.entity_calls = []
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, base + "Main?ScreenId=PM301000&FixtureCard=1")
        self.backend()
        with StdioSession(self.config_path) as facade:
            tab_id = next(item["tab_id"] for item in facade.tool("list_sites")["sites"] if item["base_url"] == base)
            snapshot = facade.tool("inspect_screen", tab_id=tab_id,
                                   target={"kind": "fields", "name": "Description", "limit": 1})
            self.assertEqual(snapshot["record_ref"]["key"], {"Project.ContractCD": "MCP0001"})
            self.assertEqual(snapshot["fields"][0]["editor_kind"], "text")
            self.assertEqual(snapshot["actions"], [])
            actions = facade.tool("inspect_screen", tab_id=tab_id, target={"kind": "actions"})
            names = [action["name"] for action in actions["actions"]]
            self.assertEqual(names.count("Activate"), 1)
            self.assertEqual(names.count("Review"), 1)
            self.assertNotIn("FixtureReview", names)
            offscreen = facade.tool("open_site", url=base + "Main?ScreenId=AA100002&FixtureScrollAction=1")["tab_id"]
            toolbar = facade.tool("inspect_screen", tab_id=offscreen, target={"kind": "actions", "name": "Reveal"})
            self.assertEqual([action["name"] for action in toolbar["actions"]], ["Reveal"])
            reveal = facade.tool("invoke_action", tab_id=offscreen, screen_id="AA100002", command="Reveal",
                                 screen_ref=toolbar["ref"])
            self.assertEqual((reveal["state"], reveal["dialog"]), ("observed_transition", "Options"))
            operation_tab = facade.tool("open_site", url=base + "Main?ScreenId=AA100004&FixtureActionOperation=1")["tab_id"]
            operation_ref = facade.tool("inspect_screen", tab_id=operation_tab)["ref"]
            operation_args = {"tab_id": operation_tab, "screen_id": "AA100004", "screen_ref": operation_ref}
            running = facade.tool("invoke_action", **operation_args, command="RunCheck")
            self.assertEqual((running["state"], running["operation"]["observations"][0]["status"]),
                             ("operation_in_progress", "in_progress"))
            completed = facade.tool("get_operation_status", tab_id=operation_tab,
                                    after=running["operation"]["observation_id"], wait_ms=4000)
            self.assertTrue(completed["observation_changed"])
            self.assertEqual(completed["observations"], [
                {"source": "longrun", "status": "completed", "message": "Check completed", "elapsed": None}])
            failed = facade.tool("invoke_action", **operation_args, command="RejectCheck")
            self.assertEqual(failed["state"], "operation_failed")
            self.assertIn({"source": "informer", "status": "failed", "message": "Check rejected. password=[redacted]"},
                          failed["operation"]["observations"])
            self.assertNotIn("fixture-secret", json.dumps(failed))
            for path in ("opaque", "addressed", "href"):
                masked = facade.tool("open_site", url=base + f"Main?ScreenId=AA100000&FixtureMaskedList={path}")["tab_id"]
                facade.tool("set_tab_mode", tab_id=masked, mode="read_only")
                source = facade.tool("inspect_screen", tab_id=masked, target={"kind": "grids", "name": "Items"})
                grid = source["grids"][0]
                grid_ref = {**source["ref"], **{name: grid[name] for name in ("name", "view", "container")}}
                opened = facade.tool("open_record", tab_id=masked, grid_ref=grid_ref, key={"Source_Ref": "SHORT_"})
                self.assertEqual((opened["state"], opened["tab_mode"]), ("opened", "read_only"))
                self.assertEqual(opened["record_ref"]["key"], {"Header.Ref": "SHORT_"})
                observed = facade.tool("wait_for", tab_id=masked,
                                       condition={"kind": "field_value", "field": "Ref", "value": "SHORT_"})
                self.assertEqual(observed["state"], "met")
            unlinked = facade.tool("open_site", url=base + "Main?ScreenId=AA100001&FixtureMaskedCard=1")["tab_id"]
            self.assertIsNone(facade.tool("inspect_screen", tab_id=unlinked)["record_ref"])
            tab_args = {"tab_id": tab_id, "screen_id": "PM301000"}
            common = facade.tool("select_tab", **tab_args, tab_name="TasksTab")
            self.assertEqual(common["state"], "selected")
            with self.assertRaises(OperationError) as ambiguous:
                facade.tool("select_tab", **tab_args, tab_name="Tasks")
            self.assertEqual(ambiguous.exception.details["code"], "ambiguous_control")
            overflow = facade.tool("select_tab", **tab_args, tab_name="BudgetTab", container="ProjectTabs")
            self.assertEqual(overflow["screen_tab"]["name"], "BudgetTab")
            self.assertEqual(overflow["state"], "selected")
            generic = facade.tool("select_tab", **tab_args, tab_name="Tasks", container="Custom tabs")
            self.assertEqual(generic["state"], "selected")
            self.assertEqual(generic["screen_tab"]["name"], "customTasks")
            self.assertTrue(generic["screen_tab"]["active"])
            status = facade.tool("get_operation_status", tab_id=tab_id)
            self.assertEqual(status["observations"][0]["status"], "completed_with_warning")
            self.assertNotIn("fixture-secret", json.dumps(status))
            stable = facade.tool("get_operation_status", tab_id=tab_id,
                                 after=status["observation_id"], wait_ms=80)
            self.assertFalse(stable["observation_changed"])
            search = facade.tool("find_screen", tab_id=tab_id, screen_id="PM.30.10.00")
            self.assertEqual(search["state"], "found")
            help_page = facade.tool("get_screen_help", tab_id=tab_id)
            self.assertIn("Billing Settings", [item["title"] for item in help_page["sections"]])
            self.assertNotIn("fixture-secret", json.dumps(help_page))
            billing_help = facade.tool("get_screen_help", tab_id=tab_id, topic="Billing Settings")
            self.assertEqual(billing_help["state"], "section_observed")
            self.assertEqual(billing_help["excerpt"], "Verify the billing period.")
            guide = facade.tool("get_screen_help", tab_id=tab_id, topic="Project guide")
            self.assertEqual(guide["state"], "section_observed")
            self.assertIn("/Help?PageID=guide", guide["url"])
            self.assertNotIn("fixture-secret", guide["url"])
            self.assertIn("billing settings", guide["excerpt"])
            workflow = facade.tool("get_screen_help", tab_id=tab_id, topic="Project workflow", wait_ms=0)
            self.assertEqual(workflow["url"], base + "Main?ScreenID=ShowWiki&pageid=story")
            if workflow["state"] == "help_pending":
                workflow = facade.tool("get_screen_help", tab_id=tab_id, topic="Project workflow")
            self.assertEqual((workflow["state"], workflow["title"]), ("section_observed", "Project workflow"))
            self.assertIn("Verify the workflow state.", workflow["excerpt"])
            self.assertEqual(facade.tool("get_screen_help", tab_id=tab_id, close=True)["state"], "help_closed")
            logs = facade.tool("read_trace", tab_id=tab_id)
            self.assertEqual(logs["entries"][0]["severity"], "error")
            self.assertNotIn("synthetic-token", json.dumps(logs))
            versions = facade.tool("get_site_info", tab_id=tab_id, source="about")
            self.assertEqual(versions["application_build"]["source"], "about")
            info = facade.tool("inspect_screen", tab_id=tab_id)
            def control(snapshot, item):
                return {**snapshot["ref"], "name": item["name"], "view": item["view"], "container": item["container"]}

            by_field = {entry["name"]: control(info, entry) for entry in info["fields"]}
            choice = facade.tool("set_field", tab_id=tab_id, field_ref=by_field["Category"], value="Beta")
            self.assertEqual(choice["state"], "updated")
            period = facade.tool("set_field", tab_id=tab_id, field_ref=by_field["Type"], value="On Demand")
            self.assertEqual(period["state"], "updated")
            updated = facade.tool("set_grid_cell", tab_id=tab_id, grid_ref=control(info, info["grids"][0]),
                                  key={"Task": "REVENUE"}, column="Amount", value="1000")
            self.assertEqual((updated["state"], updated["value"]), ("updated", "1,000.00"))
            form_grid = control(info, info["grids"][0])
            self.check_dialog_grid_checkboxes(facade, tab_args, info["record_ref"], form_grid, control)
            action = facade.tool("invoke_action", tab_id=tab_id, screen_id="PM301000", command="Activate",
                                 record_ref=info["record_ref"])
            self.assertEqual(action["state"], "observed_transition")
            feature_url = base + "Main?ScreenId=CS100000&FixtureFeature=1"
            feature_tab = facade.tool("open_site", url=feature_url)["tab_id"]
            for enabled in (True, False):
                args = {"tab_id": feature_tab, "screen_id": "CS100000"}
                feature = facade.tool("inspect_screen", tab_id=feature_tab)
                facade.tool("invoke_action", **args, command="Modify", screen_ref=feature["ref"])
                pending = facade.tool("inspect_screen", tab_id=feature_tab, target={"kind": "fields"})
                fields = {item["name"]: item for item in pending["fields"]}
                self.assertEqual(fields["Status"]["value"], "Pending Activation")
                facade.tool("set_field", tab_id=feature_tab, field_ref=control(pending, fields["Construction"]), value=enabled)
                facade.tool("invoke_action", **args, command="Enable", screen_ref=pending["ref"])
                reloaded = facade.tool("open_screen", **args, refresh=True, detail="full")
                fields = {item["name"]: item for item in reloaded["fields"]}
                self.assertEqual(fields["Status"]["value"], "Validated")
                self.assertIs(fields["Construction"]["value"], enabled)
            visible = facade.tool("read_visible", tab_id=tab_id, scope="container", container="CustomArea")
            self.assertNotIn("sensitive-dom-fixture", json.dumps(visible))
            self.assertNotIn("sensitive-dom-fixture", json.dumps(facade.tool("inspect_screen", tab_id=tab_id)))
            editor = next(item for item in visible["controls"] if item["label"] == "Custom note")
            result = facade.tool("set_field", tab_id=tab_id, visible_editor=True, value="Fixture text",
                                 field_ref={**visible["ref"], "label": editor["label"], "role": editor["editor_role"],
                                            "container": editor["container"]})
            self.assertEqual((result["state"], result["path"]), ("updated", "fallback"))
            pressed = facade.tool("press_control", **tab_args, label="Show Details", role="button",
                                  container="CustomArea", record_ref=visible["record_ref"])
            self.assertEqual((pressed["state"], pressed["dialog"]), ("observed_transition", "Details"))

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_scopes_custom_more_actions(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        url = base + "Main?ScreenId=AA100003&FixtureMoreActions="
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base],
                             action_policy={"deny": ["PolicyDenied"]})
        self.save_settings()
        self.start_chrome(profile, url)
        self.backend()
        with StdioSession(self.config_path) as facade:
            tab_id = next(item["tab_id"] for item in facade.tool("list_sites")["sites"] if item["base_url"] == base)
            args = {"tab_id": tab_id, "screen_id": "AA100003",
                    "screen_ref": facade.tool("inspect_screen", tab_id=tab_id)["ref"]}
            action = facade.tool("invoke_action", **args, command="FormApply")
            self.assertEqual(action["state"], "observed_transition")
            action = facade.tool("invoke_action", **args, command="GridApply", scope="grid", container="ItemsGrid")
            self.assertEqual(action["state"], "observed_transition")
            self.assertEqual(self.more_action_value(facade, tab_id), "2 GridApply")

            tab_id = facade.tool("open_site", url=url + "form")["tab_id"]
            args.update(tab_id=tab_id, screen_ref=facade.tool("inspect_screen", tab_id=tab_id)["ref"])
            visible = facade.tool("read_visible", tab_id=tab_id, scope="container", container="FormToolbar")
            items = {item["name"]: item for item in visible["controls"]}
            self.assertIn("Corrections", visible["text"])
            self.assertNotIn("Corrections", {item["label"] for item in items.values()})
            self.assertEqual((items["FormApply"]["label"], items["FormApply"]["kind"], items["FormApply"]["container"]),
                             ("Correct", "menuitem", "FormToolbar"))
            self.assertTrue(items["FormApply"]["enabled"])
            for name in ("DisabledAction", "Inherited", "AriaDisabled", "ClassDisabled", "NativeDisabled"):
                self.assertFalse(items[name]["enabled"], name)

            for command, label, error in (("DisabledAction", "Blocked", "control_unavailable"),
                                          ("Covered", "Covered", "control_unavailable"),
                                          ("Duplicate", "Duplicate", "ambiguous_control"),
                                          ("PolicyDenied", "Restricted action", "action_restricted")):
                for tool, target in (("invoke_action", {"command": command}),
                                     ("press_control", {"label": label, "role": "menuitem"})):
                    with self.subTest(tool=tool, error=error):
                        with self.assertRaises(OperationError) as failure:
                            facade.tool(tool, **args, **target, container="FormToolbar")
                        self.assertEqual((failure.exception.details["code"], failure.exception.details["outcome"]),
                                         (error, "not_applied"))
                        if command == "DisabledAction":
                            self.assertEqual(failure.exception.details["availability"], "disabled")
            with self.assertRaises(OperationError) as failure:
                facade.tool("press_control", **args, label="Correc", role="menuitem", container="FormToolbar")
            self.assertEqual(failure.exception.details["code"], "control_unavailable")
            self.assertEqual(failure.exception.details.get("candidates"), ["Correct"])
            with self.assertRaises(OperationError) as failure:
                facade.tool("press_control", **args, label="Correct", role="menuitem", container="ItemsGrid")
            self.assertEqual(failure.exception.details["code"], "control_unavailable")
            stale_ref = {**args["screen_ref"], "context": {**args["screen_ref"]["context"], "branch": "OTHER"}}
            stale = {**args, "screen_ref": stale_ref}
            for tool, target in (("invoke_action", {"command": "FormApply"}),
                                 ("press_control", {"label": "Correct", "role": "menuitem"})):
                with self.assertRaises(OperationError) as failure:
                    facade.tool(tool, **stale, **target)
                self.assertEqual(failure.exception.details["code"], "stale_reference")
            self.assertEqual(self.more_action_value(facade, tab_id), "0")
            action = facade.tool("press_control", **args, label="Correct", role="menuitem", container="FormToolbar")
            self.assertEqual((action["state"], action["path"]), ("observed_transition", "fallback"))
            self.assertEqual(self.more_action_value(facade, tab_id), "1 FormApply")

            tab_id = facade.tool("open_site", url=url + "grid")["tab_id"]
            args.update(tab_id=tab_id, screen_ref=facade.tool("inspect_screen", tab_id=tab_id)["ref"])
            action = facade.tool("press_control", **args, label="Correct", role="menuitem", container="ItemsGrid")
            self.assertEqual(action["state"], "observed_transition")
            self.assertEqual(self.more_action_value(facade, tab_id), "1 GridApply")

            tab_id = facade.tool("open_site", url=url)["tab_id"]
            args.update(tab_id=tab_id, screen_ref=facade.tool("inspect_screen", tab_id=tab_id)["ref"])
            facade.tool("press_control", **args, label="FormToolbar_MenuOpener", role="button")
            menu = facade.tool("read_visible", tab_id=tab_id)
            self.assertTrue(any(control["name"] == "FormApply" for control in menu["controls"]))

            tab_id = facade.tool("open_site", url=url + "form")["tab_id"]
            args.update(tab_id=tab_id, screen_ref=facade.tool("inspect_screen", tab_id=tab_id)["ref"])
            facade.tool("set_tab_mode", tab_id=tab_id, mode="read_only")
            for tool, target in (("invoke_action", {"command": "FormApply"}),
                                 ("press_control", {"label": "Correct", "role": "menuitem"})):
                with self.assertRaises(OperationError) as failure:
                    facade.tool(tool, **args, **target)
                self.assertEqual(failure.exception.details["code"], "read_only_tab")
            self.assertEqual(self.more_action_value(facade, tab_id), "0")

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_verifies_off_tab_save_and_exact_delete(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        url = base + "Main?ScreenId=AA100004&FixtureRecordOperations=1"
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, url)
        self.backend()
        with StdioSession(self.config_path) as facade:
            tab_id = next(item["tab_id"] for item in facade.tool("list_sites")["sites"] if item["base_url"] == base)
            args = {"tab_id": tab_id, "screen_id": "AA100004"}

            def lines():
                facade.tool("select_tab", **args, tab_name="LinesTab", container="DocumentTabs")
                snapshot = facade.tool("inspect_screen", tab_id=args["tab_id"])
                return snapshot["record_ref"], {**snapshot["ref"], "name": "Lines"}

            record_ref, grid_ref = lines()
            edited = facade.tool("set_grid_cell", tab_id=tab_id, grid_ref=grid_ref, key={"ID": "A"}, column="Qty", value="15")
            self.assertEqual((edited["state"], edited["value"]), ("updated", "15"))
            saved = facade.tool("save_record", tab_id=tab_id, record_ref=record_ref)
            self.assertEqual((saved["state"], saved["verification"], saved["verified_edits"]),
                             ("saved", "persisted_edits_observed", 1))

            blocked_tab = facade.tool("open_site", url=url + "&FixtureMultiSelection=1")["tab_id"]
            args["tab_id"] = blocked_tab
            blocked_ref, blocked_grid = lines()
            with self.assertRaises(OperationError) as multiple:
                facade.tool("press_control", **args, label="Delete row", role="button", record_ref=blocked_ref,
                            row_target={"grid_ref": blocked_grid, "key": {"ID": "B"}})
            self.assertEqual(multiple.exception.details["reason"], "other_rows_selected")
            self.assertEqual(len(facade.tool("read_grid", tab_id=blocked_tab, grid_ref=blocked_grid, limit=3)["rows"]), 2)

            args["tab_id"] = tab_id
            record_ref, grid_ref = lines()
            facade.tool("invoke_action", **args, scope="grid", container="Lines", command="insert", record_ref=record_ref)
            added = facade.tool("read_grid", tab_id=tab_id, grid_ref=grid_ref, limit=4)
            self.assertEqual([row["values"]["ID"] for row in added["rows"]], ["A", "B", "NEW"])
            with self.assertRaises(OperationError) as untargeted:
                facade.tool("invoke_action", **args, scope="grid", container="Lines", command="delete", record_ref=record_ref)
            self.assertEqual(untargeted.exception.details["code"], "grid_row_target_required")
            removed = facade.tool("invoke_action", **args, scope="grid", command="delete", record_ref=record_ref,
                                  row_target={"grid_ref": grid_ref, "key": {"ID": "B"}})
            self.assertEqual(removed["row_removal"], "absent_in_current_grid")
            facade.tool("save_record", tab_id=tab_id, record_ref=record_ref)
            facade.tool("open_screen", **args, refresh=True, record_ref=record_ref)
            record_ref, grid_ref = lines()
            remaining = facade.tool("read_grid", tab_id=tab_id, grid_ref=grid_ref, limit=4)
            self.assertEqual([row["values"] for row in remaining["rows"]], [{"ID": "A", "Qty": "15"}, {"ID": "NEW", "Qty": "0"}])

            facade.tool("invoke_action", **args, scope="form", command="ShowResult", record_ref=record_ref)
            closed = facade.tool("invoke_action", **args, scope="dialog", command="Close", record_ref=record_ref)
            self.assertEqual((closed["state"], closed["dialog"], closed["dispatch"]["site_requests_started"]),
                             ("observed_transition", None, 0))

            facade.tool("invoke_action", **args, scope="form", command="AttemptNavigation", record_ref=record_ref)
            blocked = facade.tool("inspect_screen", tab_id=tab_id)
            self.assertEqual((blocked["dialog_kind"], blocked["recovery_record_ref"]), ("native", record_ref))
            recovered = facade.tool("open_screen", **args, refresh=True, discard_changes=True, record_ref=record_ref)
            self.assertEqual((recovered["recovered_prompt"], recovered["record_ref"]), ("beforeunload", record_ref))

            delete = facade.tool("invoke_action", **args, scope="form", command="Delete", record_ref=record_ref)
            self.assertEqual(delete["dialog"], "Confirm Action")
            facade.tool("invoke_action", **args, scope="dialog", command="Confirm", record_ref=record_ref)
            facade.tool("open_screen", **args, refresh=True)
            listing = facade.tool("inspect_screen", tab_id=tab_id)
            documents = facade.tool("read_grid", tab_id=tab_id, grid_ref={**listing["ref"], "name": "Documents"}, limit=3)
            self.assertEqual([row["values"] for row in documents["rows"]], [{"Ref": "OTHER", "Hours": "01:00"}])
            self.assertEqual(documents["columns"], ["Ref", "Hours"])
            self.assertEqual(documents["totals"], {"Hours": "01:00"})
            self.assertFalse(documents["more_rows"])

            for editor, value, displayed in (("duration", "2h 5m", "2h 05m"), ("date", "12/16/2026", "12/16/2026")):
                with self.subTest(editor=editor):
                    editor_tab = facade.tool("open_site", url=url + "&FixtureEditor=" + editor)["tab_id"]
                    args["tab_id"] = editor_tab
                    record_ref, grid_ref = lines()
                    edited = facade.tool("set_grid_cell", tab_id=editor_tab, grid_ref=grid_ref, key={"ID": "A"},
                                         column="Qty", value=value)
                    self.assertEqual((edited["state"], edited["value"]), ("updated", displayed))
                    saved = facade.tool("save_record", tab_id=editor_tab, record_ref=record_ref)
                    self.assertEqual((saved["state"], saved["verification"]), ("saved", "persisted_edits_observed"))

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_rich_text_and_lookup_choices(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        profile = self.directory / "chrome-test"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, base + "Main?ScreenId=AA100005&FixtureEditors=1")
        self.backend()
        with StdioSession(self.config_path) as facade:
            tab_id = next(item["tab_id"] for item in facade.tool("list_sites")["sites"] if item["base_url"] == base)
            snapshot = facade.tool("inspect_screen", tab_id=tab_id)
            fields = {field["name"]: field for field in snapshot["fields"]}
            self.assertEqual((fields["Question"]["label"], fields["Question"]["editor_kind"]), ("Question", "rich_text"))
            self.assertNotIn("format$text", fields)
            self.assertFalse(fields["Isolated"]["editable"])
            with self.assertRaises(OperationError) as isolated:
                facade.tool("set_field", tab_id=tab_id, field_ref={**snapshot["ref"], "name": "Isolated"}, value="Outside")
            self.assertEqual(isolated.exception.details["code"], "control_unavailable")

            selector = {**snapshot["ref"], "name": "Choice"}
            lookup = facade.tool("open_lookup", tab_id=tab_id, field_ref=selector)
            self.assertEqual(lookup["keys"], ["CODE-A", "CODE-B"])
            self.assertEqual(lookup["choices"][1], {"key": "CODE-B", "caption": "Visible Beta",
                "key_source": "rendered_key", "values": {"Caption": "Visible Beta", "Description": "Description for Visible Beta"}})
            picked = facade.tool("select_lookup", tab_id=tab_id, field_ref=selector, key="Visible Beta")
            self.assertEqual((picked["state"], picked["lookup_choice"]["key"]), ("updated", "CODE-B"))

            question = "<b>Literal text</b>\nSecond line"
            for name, value in (("Question", question), ("Answer", "")):
                edited = facade.tool("set_field", tab_id=tab_id, field_ref={**snapshot["ref"], "name": name}, value=value)
                self.assertEqual(edited["state"], "updated", edited)
                self.assertEqual([(field["name"], field["value"]) for field in edited["changed_fields"]], [(name, value)])
            saved = facade.tool("save_record", tab_id=tab_id, record_ref=snapshot["record_ref"])
            self.assertEqual((saved["state"], saved["verification"], saved["verified_edits"]),
                             ("saved", "persisted_edits_observed", 3), saved)

    @staticmethod
    def more_action_value(facade, tab_id):
        result = facade.tool("inspect_screen", tab_id=tab_id, target={"kind": "fields", "name": "LastCommand"})
        return result["fields"][0]["value"]

    def check_dialog_grid_checkboxes(self, facade, args, record_ref, form_grid, control):
        tab_id = args["tab_id"]
        facade.tool("invoke_action", **args, command="ShowLines", record_ref=record_ref)
        snapshot = facade.tool("inspect_screen", tab_id=tab_id, target={"kind": "grids"})
        self.assertIn("dialog_ref", snapshot["ref"])
        ref = control(snapshot, snapshot["grids"][0])
        with self.assertRaises(OperationError) as background:
            facade.tool("read_grid", tab_id=tab_id, grid_ref=form_grid, limit=2)
        self.assertEqual(background.exception.details["code"], "stale_reference")
        rows = facade.tool("read_grid", tab_id=tab_id, grid_ref=ref, limit=2)["rows"]
        self.assertEqual([row["values"]["Selected"] for row in rows], [False, True])
        edit = {"tab_id": tab_id, "grid_ref": ref, "column": "Selected"}
        with self.assertRaises(OperationError) as read_only:
            facade.tool("set_grid_cell", **edit, key={"Task": "COST"}, value=False)
        self.assertEqual(read_only.exception.details["code"], "grid_cell_read_only")
        with self.assertRaises(OperationError) as invalid:
            facade.tool("set_grid_cell", **edit, key={"Task": "REVENUE"}, value="true")
        self.assertEqual(invalid.exception.details["code"], "invalid_grid_value")
        filtered = facade.tool("filter_grid", tab_id=tab_id, grid_ref=ref,
                               filter={"operator": "contains", "value": "REVENUE"})
        self.assertEqual((filtered["state"], filtered["rows_visible"]), ("filtered", 1))
        checked = facade.tool("set_grid_cell", **edit, key={"Task": "REVENUE"}, value=True)
        self.assertEqual(checked["changed_cells"]["Selected"], {"previous": False, "value": True})
        unchanged = facade.tool("set_grid_cell", **edit, key={"Task": "REVENUE"}, value=True)
        self.assertEqual(unchanged["state"], "unchanged")
        row = facade.tool("read_grid", tab_id=tab_id, grid_ref=ref, limit=1)["rows"][0]
        self.assertIs(row["values"]["Selected"], True)
        unchecked = facade.tool("set_grid_cell", **{**edit, "column": "Selection"},
                                row_index=row["index"], row_id=row["row_id"], value=False)
        self.assertEqual((unchecked["state"], unchecked["value"]), ("updated", False))
        notified = facade.tool("set_grid_cell", **{**edit, "column": "Notify"}, key={"Task": "REVENUE"}, value=True)
        self.assertEqual(notified["changed_cells"]["Notify"], {"previous": False, "value": True})
        facade.tool("invoke_action", **args, command="Close", scope="dialog", record_ref=snapshot["record_ref"],
                    screen_ref=snapshot["ref"])
        facade.tool("invoke_action", **args, command="ShowLines", record_ref=record_ref)
        with self.assertRaises(OperationError) as reopened:
            facade.tool("set_grid_cell", **edit, key={"Task": "REVENUE"}, value=True)
        self.assertEqual(reopened.exception.details["code"], "stale_reference")
        fresh = facade.tool("inspect_screen", tab_id=tab_id, target={"kind": "grids"})
        facade.tool("invoke_action", **args, command="Close", scope="dialog", record_ref=fresh["record_ref"],
                    screen_ref=fresh["ref"])

    @unittest.skipUnless(os.environ.get("ACUMATICA_TEST_CHROME"), "Set ACUMATICA_TEST_CHROME to run in installed Chrome")
    def test_real_chrome_changes_verified_shell_context(self):
        site = ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite)
        self.addCleanup(site.server_close)
        Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        base = f"http://127.0.0.1:{site.server_port}/Demo/"
        profile = self.directory / "chrome-shell"
        self.settings.update(chrome_data_dirs=[str(profile)], site_base_urls=[base])
        self.save_settings()
        self.start_chrome(profile, base + "Main?ScreenId=AA100001&FixtureShell=1")
        self.backend()
        with StdioSession(self.config_path) as facade:
            tab_id = facade.tool("list_sites")["sites"][0]["tab_id"]
            args = {"tab_id": tab_id}
            org = facade.tool("inspect_shell", **args, target="organization")
            self.assertTrue(org["popup_closed"], org)
            self.assertEqual([(group["id"], [branch["id"] for branch in group["branches"]]) for group in org["companies"]],
                             [("GROUP", ["NORTH", "SOUTH"]), ("SOLO", ["SOLO"])])
            with self.assertRaises(OperationError) as required:
                facade.tool("select_organization", **args, shell_ref=org["ref"], company="GROUP")
            self.assertEqual(required.exception.details["code"], "organization_branch_required")

            settings = facade.tool("inspect_shell", **args, target="settings")
            self.assertEqual({row["name"] for row in settings["settings"]}, {"link", "trace", "about"})
            link = facade.tool("inspect_shell", **args, target="link")
            self.assertEqual(link["link"], {"url": base + "Main?ScreenId=AA100001", "scope": "screen"})
            self.assertTrue(link["dialog_closed"], link)

            before = facade.tool("inspect_screen", **args)
            changed = facade.tool("set_business_date", **args, shell_ref=org["ref"], date="2020-03-01")
            self.assertEqual((changed["state"], changed["date_iso"]), ("business_date_updated", "2020-03-01"), changed)
            exact = facade.tool("inspect_shell", **args, target="business_date")
            self.assertEqual(exact["date_iso"], "2020-03-01", exact)
            self.assertTrue(exact["popup_closed"], exact)
            with self.assertRaises(OperationError) as stale:
                facade.tool("invoke_action", **args, screen_id="AA100001", screen_ref=before["ref"], command="EditDraft")
            self.assertEqual(stale.exception.details["code"], "stale_reference")

            selected = facade.tool("select_organization", **args, shell_ref=exact["ref"], company="SOLO")
            self.assertEqual(selected["state"], "organization_selected", selected)
            self.assertEqual((selected["context"]["company"], selected["context"]["branch"]), ("Solo Company", "Solo Company"))
            fresh = facade.tool("inspect_screen", **args)
            facade.tool("invoke_action", **args, screen_id="AA100001", screen_ref=fresh["ref"], command="EditDraft")
            shell = facade.tool("inspect_shell", **args)
            with self.assertRaises(OperationError) as dirty:
                facade.tool("set_business_date", **args, shell_ref=shell["ref"], date="2020-03-02")
            self.assertEqual(dirty.exception.details["code"], "unsaved_changes")
            facade.tool("set_tab_mode", **args, mode="read_only")
            with self.assertRaises(OperationError) as read_only:
                facade.tool("select_organization", **args, shell_ref=shell["ref"], company="GROUP", branch="NORTH")
            self.assertEqual(read_only.exception.details["code"], "read_only_tab")

    def start_chrome(self, profile, url):
        chrome = subprocess.Popen(
            [os.environ["ACUMATICA_TEST_CHROME"], "--headless", f"--user-data-dir={profile}",
             "--remote-debugging-port=0", "--no-first-run", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop, chrome)
        self.addCleanup(self.stop_chrome, profile, chrome)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and chrome.poll() is None:
            try:
                debug_endpoint(profile)
                break
            except (ValueError, OSError):
                time.sleep(0.1)
        else:
            detail = chrome.stderr.read().decode(errors="replace") if chrome.poll() is not None else "timed out"
            self.fail(f"Chrome did not expose CDP: {detail}")

    @staticmethod
    def stop_chrome(profile, process):
        async def close():
            browser = Browser(profile, False)
            if await browser.connect():
                try:
                    await browser.cdp.call("Browser.close")
                except OperationError:
                    pass
                finally:
                    await browser.cdp.close()

        if process.poll() is None:
            asyncio.run(close())
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
