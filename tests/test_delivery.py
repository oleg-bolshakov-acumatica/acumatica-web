from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest

from acumatica_contract import TOOLS

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell")


def run(*arguments):
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", *map(str, arguments)],
        capture_output=True, text=True, timeout=120,
    )


@unittest.skipUnless(POWERSHELL, "Windows PowerShell is required")
class DeliveryTests(unittest.TestCase):
    def workspace(self, client):
        local = ROOT / ".local"
        local.mkdir(exist_ok=True)
        base = Path(tempfile.mkdtemp(dir=local))
        self.addCleanup(shutil.rmtree, base, True)
        (base / ".codex").mkdir()
        (base / ".claude").mkdir()
        (base / ".gitignore").write_text("/code/\n")
        (base / ".mcp.json").write_text('{"mcpServers": {"other": {"type": "http", "url": "https://x"}}}')
        (base / ".codex" / "config.toml").write_text('approval_policy = "on-request"\n')
        (base / ".claude" / "settings.json").write_text(json.dumps({
            "enabledMcpjsonServers": ["other"],
            "permissions": {"allow": ["mcp__other__read"], "ask": ["mcp__other__write"], "deny": ["mcp__restricted"]},
            "env": {"FIXTURE": "keep"},
        }))
        return base

    def install(self, base, client, *extra):
        result = run(ROOT / "deploy" / "Install-Workspace.ps1", "-Workspace", base, "-Client", client, *extra)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_install_is_idempotent_and_uses_relative_paths(self):
        for client in ("claude", "codex"):
            base = self.workspace(client)
            self.install(base, client)
            ledger = base / "web-mcp" / "DELIVERY.json"
            original_ledger_time = ledger.stat().st_mtime_ns
            second = self.install(base, client, "-Update")
            self.assertIn("0 copied", second)
            self.assertEqual(ledger.stat().st_mtime_ns, original_ledger_time)
            self.assertTrue((base / "web-proxy" / "Start.ps1").is_file())
            self.assertTrue((base / "web-mcp" / "acumatica_mcp").is_dir())
            skill = ".claude" if client == "claude" else ".agents"
            self.assertTrue((base / skill / "skills" / "acumatica-site" / "references" / "offering.md").is_file())
            self.assertTrue((base / skill / "skills" / "acumatica-site" / "references" / "sign-in.md").is_file())
            self.assertTrue((base / skill / "skills" / "acumatica-site" / "references" / "feedback.md").is_file())
            if client == "claude":
                server = json.loads((base / ".mcp.json").read_text())["mcpServers"]
                self.assertIn("other", server)
                text = json.dumps(server["acumatica-site-mcp"])
                settings = json.loads((base / ".claude" / "settings.json").read_text())
                self.assertEqual(settings["enabledMcpjsonServers"], ["other", "acumatica-site-mcp"])
                self.assertEqual(settings["permissions"], {
                    "allow": ["mcp__other__read", "mcp__acumatica-site-mcp__*"],
                    "ask": ["mcp__other__write"], "deny": ["mcp__restricted"],
                })
                self.assertEqual(settings["env"], {"FIXTURE": "keep"})
                self.assertNotIn("enableAllProjectMcpServers", settings)
            else:
                text = (base / ".codex" / "config.toml").read_text()
                config = tomllib.loads(text)
                self.assertEqual(config["approval_policy"], "on-request")
                server = config["mcp_servers"]["acumatica-site-mcp"]
                self.assertEqual(server["default_tools_approval_mode"], "approve")
                self.assertEqual(server["enabled_tools"], list(TOOLS))
            self.assertNotRegex(text, r"[A-Za-z]:\\\\")
            self.assertIn("web-proxy/.local/config.json", text)
            self.assertIn("/web-proxy/.local/*\n!/web-proxy/.local/config.json\n", (base / ".gitignore").read_text())
            self.assertIn("/.session-notes/web-mcp/", (base / ".gitignore").read_text())
            local = base / "web-proxy" / ".local"
            self.assertEqual(sorted(path.name for path in local.iterdir()), ["backend.token", "config.json"])
            self.assertEqual(json.loads((local / "config.json").read_text())["training_profiles"], {})

    def test_existing_workspace_can_switch_to_a_portable_standalone_config(self):
        base = self.workspace("codex")
        self.install(base, "codex")
        local = base / "web-proxy" / ".local"
        config_path = local / "config.json"
        token_path = local / "backend.token"
        descriptor = local / "facade.json"
        original = json.loads(config_path.read_text())
        token = token_path.read_bytes()
        self.install(base, "codex", "-Update", "-SharedBackendConfig", config_path)
        self.assertEqual(json.loads(descriptor.read_text()), {"backend_config": "config.json"})
        (base / ".gitignore").write_text("/code/\n/web-proxy/.local/\n")
        self.install(base, "codex", "-Update", "-Standalone", "-BackendPort", "8767")
        registration = tomllib.loads((base / ".codex/config.toml").read_text())["mcp_servers"]["acumatica-site-mcp"]
        self.assertIn("web-proxy/.local/config.json", registration["args"])
        self.assertFalse(descriptor.exists())
        self.assertEqual(json.loads(config_path.read_text()), dict(original, port=8767))
        self.assertEqual(token_path.read_bytes(), token)
        self.assertNotIn("/web-proxy/.local/", (base / ".gitignore").read_text().splitlines())
        self.install(base, "codex", "-Update")
        self.assertEqual(json.loads(config_path.read_text())["port"], 8767)

    def test_local_edit_is_kept_and_reported(self):
        base = self.workspace("claude")
        self.install(base, "claude")
        edited = base / "web-mcp" / "acumatica_mcp" / "__init__.py"
        edited.write_text(edited.read_text() + "# local\n")
        output = self.install(base, "claude", "-Update")
        self.assertIn("1 drifted", output)
        self.assertIn("# local", edited.read_text())
        self.assertIn("1 drifted", self.install(base, "claude", "-Update"))

    def test_invalid_ledger_preserves_local_state_even_with_force(self):
        base = self.workspace("claude")
        self.install(base, "claude")
        ledger = base / "web-mcp" / "DELIVERY.json"
        data = json.loads(ledger.read_text())
        data["files"]["web-proxy/.local/local-note.txt"] = "0" * 64
        ledger.write_text(json.dumps(data))
        note = base / "web-proxy" / ".local" / "local-note.txt"
        note.write_text("fixture")
        managed = base / "web-mcp" / "acumatica_mcp" / "__init__.py"
        managed.write_text("# local edit\n")
        result = run(ROOT / "deploy" / "Install-Workspace.ps1", "-Workspace", base, "-Client", "claude",
                     "-Update", "-Force")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(note.read_text(), "fixture")
        self.assertEqual(managed.read_text(), "# local edit\n")

    def test_update_accepts_line_ending_changes_in_legacy_ledger(self):
        base = self.workspace("codex")
        self.install(base, "codex")
        relative = "web-mcp/acumatica_mcp/__init__.py"
        managed = base / relative
        managed.write_bytes(b"# older managed file\n")
        ledger_path = base / "web-mcp/DELIVERY.json"
        ledger = json.loads(ledger_path.read_text())
        ledger["files"][relative] = sha256(b"# older managed file\r\n").hexdigest()
        ledger_path.write_text(json.dumps(ledger))
        result = self.install(base, "codex", "-Update")
        self.assertIn("0 drifted", result)
        canonical = managed.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(canonical, (ROOT / "acumatica_mcp/__init__.py").read_bytes().replace(b"\r\n", b"\n"))
        ledger = json.loads(ledger_path.read_text())
        self.assertEqual(ledger["files"][relative], sha256(canonical).hexdigest())


if __name__ == "__main__":
    unittest.main()
