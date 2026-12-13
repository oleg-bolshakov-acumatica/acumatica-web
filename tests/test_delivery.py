import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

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
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        (base / ".codex").mkdir()
        (base / ".gitignore").write_text("/code/\n")
        (base / ".mcp.json").write_text('{"mcpServers": {"other": {"type": "http", "url": "https://x"}}}')
        (base / ".codex" / "config.toml").write_text('approval_policy = "on-request"\n')
        return base

    def install(self, base, client, *extra):
        result = run(ROOT / "deploy" / "Install-Workspace.ps1", "-Workspace", base, "-Client", client, *extra)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_install_is_idempotent_and_uses_relative_paths(self):
        for client in ("claude", "codex"):
            base = self.workspace(client)
            self.install(base, client)
            second = self.install(base, client, "-Update")
            self.assertIn("0 copied", second)
            self.assertTrue((base / "web-proxy" / "Start.ps1").is_file())
            self.assertTrue((base / "web-mcp" / "acumatica_mcp").is_dir())
            skill = ".claude" if client == "claude" else ".agents"
            self.assertTrue((base / skill / "skills" / "acumatica-site" / "references" / "offering.md").is_file())
            if client == "claude":
                server = json.loads((base / ".mcp.json").read_text())["mcpServers"]
                self.assertIn("other", server)
                text = json.dumps(server["acumatica-site-mcp"])
            else:
                text = (base / ".codex" / "config.toml").read_text()
            self.assertNotRegex(text, r"[A-Za-z]:\\\\")
            self.assertIn("web-proxy/.local/config.json", text)
            self.assertIn("/web-proxy/.local/", (base / ".gitignore").read_text())
            local = base / "web-proxy" / ".local"
            self.assertEqual(sorted(path.name for path in local.iterdir()), ["backend.token", "config.json"])
            self.assertEqual(json.loads((local / "config.json").read_text())["training_profiles"], {})

    def test_local_edit_is_kept_and_reported(self):
        base = self.workspace("claude")
        self.install(base, "claude")
        edited = base / "web-mcp" / "acumatica_mcp" / "__init__.py"
        edited.write_text(edited.read_text() + "# local\n")
        output = self.install(base, "claude", "-Update")
        self.assertIn("1 drifted", output)
        self.assertIn("# local", edited.read_text())
        self.assertIn("1 drifted", self.install(base, "claude", "-Update"))


if __name__ == "__main__":
    unittest.main()
