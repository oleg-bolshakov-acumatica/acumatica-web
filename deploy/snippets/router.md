## Interactive site work (on request)

`acumatica-site-mcp` (facade in `web-mcp/`, local backend in `web-proxy/`, base skill `acumatica-site`) works in a live Acumatica site through the user's Chrome. It is a supporting capability, not a workflow mode.

- The user always starts the backend with `web-proxy/Start.ps1`. After an explicit request or an accepted offer for live site work, reuse an existing tab or call `open_site` with the intended URL. The MCP starts its managed Chrome if needed and opens the site without separate startup approval.
- An explicit request for live site work is already a yes. If the backend is stopped, ask the user to run `web-proxy/Start.ps1` from the backend's owning installation. After an interrupted write with an unknown outcome, read the original record and operation status before deciding whether to retry.
- When the specialized tool and applicable MCP fallbacks are exhausted, stop and ask the user for the specific manual step. If a write may already have reached the server, ask the user to check its effect first. Resume with fresh evidence after the user responds.
- Before a long live scenario, check the installed toolkit's limits and verify the scenario prerequisites. Get user authorization for any site configuration change.
- Offer a live check once when it would change a decision or remove a doubt: analyzing a support request or a bug, or testing part of a feature. For a support request take the site from its description. Otherwise ask the user for the URL. See the `acumatica-site` skill, `references/offering.md`.
- For analysis make the tab read-only (`set_tab_mode`) before reading. Edit only for testing, with the user's agreement, and never on a production site.
- Append Web MCP problems and workarounds to `.session-notes/web-mcp/feedback.md`, the shared toolkit feedback file for this workspace. Record any toolkit findings returned by a delegated site operator. Follow the `acumatica-site` skill's feedback reference.
- It does not replace SQL, Jira, Wiki, or code evidence. Check the setup without Chrome with `web-mcp/scripts/Check-WebMcp.ps1`.
