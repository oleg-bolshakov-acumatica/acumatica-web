@AGENTS.md

## Claude Code notes

- The project-scoped MCP server `acumatica-site-mcp` is registered in `.mcp.json`. Approve it on first start. The backend (`Start-Backend.ps1`) runs separately and must be started before tool calls; `tools/list` works without it.
- The Acumatica workflow skill lives in `skills/acumatica-site/` and is exposed to Claude Code through `.claude/skills/acumatica-site/SKILL.md`.
