# web-proxy

Local backend for `acumatica-site-mcp`. It drives Chrome through CDP and serves the facade in `../web-mcp` on the loopback port set in `.local/config.json`.

- Delivered by `deploy/Install-Workspace.ps1` from the `codex-web` toolkit. Do not edit these files here.
- Start it yourself, only when you want live site work: right-click `Start.ps1` and choose **Run with PowerShell**, then approve the elevation prompt. The window stays open and closing it stops the backend. No hook, script, or agent starts it for you.
- The repository includes `.local/config.json`. First start creates a random `.local/backend.token` if needed. Git ignores the token, managed Chrome profile, and password files.
- Use relative paths in `.local/config.json` when setting the agent's `action_policy`, training profiles, or known record keys. Keep each training password in an ignored file and reference it with `password_file`. Restart the backend after a change.
- Check health without Chrome: `scripts/Smoke-Test-WebProxy.ps1`.
