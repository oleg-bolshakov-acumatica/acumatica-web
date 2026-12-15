## Acumatica site toolkit (web-mcp, web-proxy)

The `acumatica-site-mcp` facade in `web-mcp/` connects to the Acumatica backend from `web-proxy/`. The base skill is `acumatica-site`. See `web-mcp/VERSION` for the installed version.

- For a standalone workspace, run `web-proxy/Start.ps1` when you need live site work. When sharing a backend, run the launcher once from the owning installation.
- Run `web-mcp/scripts/Check-WebMcp.ps1` to check tool discovery and add `-Invoke` to verify an authenticated call to the running backend.
- The project pre-approves calls to the Web MCP tools after workspace trust. Open the `acumatica-site` skill for test-site sign-in and the shared feedback log at `.session-notes/web-mcp/feedback.md`.
- The repository includes `web-proxy/.local/config.json` with the standalone port and relative file paths. `web-proxy/Start.ps1` creates the local token on first start. Git ignores the token, Chrome data, and password files. A shared installation uses a relative reference in ignored `web-proxy/.local/facade.json`.
- Update from the toolkit with `deploy/Install-Workspace.ps1 -Workspace <path> -Client {{CLIENT}} -Update -ApplyDocs`. To connect this workspace to an existing backend, also pass `-SharedBackendConfig <path-to-backend-config.json>`. After updating, start the matching backend version and reconnect the MCP server to load its tool catalog.
