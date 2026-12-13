# web-mcp

Stdio MCP facade for live work in an Acumatica site (`acumatica-site-mcp`). It forwards tool calls to the local backend in `../web-proxy`.

- Delivered by `deploy/Install-Workspace.ps1` from the `codex-web` toolkit. Do not edit these files here. Change them in `codex-web` and update the workspace.
- The facade is inert. `tools/list` works without the backend. Nothing opens Chrome until a tool is called, and the agent never starts the backend.
- Check the setup without Chrome: `scripts/Check-WebMcp.ps1`.
- Version and file hashes: `VERSION` and `DELIVERY.json`.
