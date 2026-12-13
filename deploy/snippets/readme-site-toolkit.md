## Acumatica site toolkit (web-mcp, web-proxy)

Optional live work in an Acumatica site. `web-mcp/` is the stdio facade and `web-proxy/` is the local backend. Both are delivered from the `codex-web` toolkit by `deploy/Install-Workspace.ps1`. Do not edit them here.

- Start the backend only when you want live site work: run `web-proxy/Start.ps1` and approve the elevation prompt. Nothing else starts it.
- Check the setup without Chrome: `web-mcp/scripts/Check-WebMcp.ps1`, and `web-proxy/scripts/Smoke-Test-WebProxy.ps1` once the backend runs.
- Local settings, tokens, and training logins live in `web-proxy/.local/` (git-ignored). Restrict the agent with `action_policy` in `.local/config.json`.
- Update from the toolkit: `deploy/Install-Workspace.ps1 -Workspace <path> -Client <claude|codex> -Update`, then commit the result here.
