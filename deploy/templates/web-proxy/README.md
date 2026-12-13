# web-proxy

Local backend for `acumatica-site-mcp`. It drives Chrome through CDP and serves the facade in `../web-mcp` on `127.0.0.1:8766`.

- Delivered by `deploy/Install-Workspace.ps1` from the `codex-web` toolkit. Do not edit these files here.
- Start it yourself, only when you want live site work: right-click `Start.ps1` and choose **Run with PowerShell**, then approve the elevation prompt. The window stays open and closing it stops the backend. No hook, script, or agent starts it for you.
- First run creates `.local/config.json` from `config/web-proxy.config.example.json` and a random token. `.local/` is git-ignored. Keep training logins and password files there only.
- Edit `.local/config.json` to restrict the agent (`action_policy`), to add training profiles, and to set known record keys. Restart the backend after a change.
- Check health without Chrome: `scripts/Smoke-Test-WebProxy.ps1`.
