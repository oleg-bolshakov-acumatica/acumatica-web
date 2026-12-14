## Acumatica site toolkit (web-mcp, web-proxy)

The `acumatica-site-mcp` facade in `web-mcp/` connects to the Acumatica backend from `web-proxy/`. The base skill is `acumatica-site`. See `web-mcp/VERSION` for the installed version.

- For a standalone workspace, run `web-proxy/Start.ps1` when you need live site work. When sharing a backend, run the launcher once from the owning installation.
- Run `web-mcp/scripts/Check-WebMcp.ps1` to check tool discovery and add `-Invoke` to verify an authenticated call to the running backend.
- Standalone settings and tokens live in ignored `web-proxy/.local/`. A shared installation uses the owning backend's configuration and stores its path in ignored `web-proxy/.local/facade.json`.
- Update from the toolkit with `deploy/Install-Workspace.ps1 -Workspace <path> -Client {{CLIENT}} -Update -ApplyDocs`. To connect this workspace to an existing backend, also pass `-SharedBackendConfig <path-to-backend-config.json>`. After updating, start the matching backend version and reconnect the MCP server to load its tool catalog.
