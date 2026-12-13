## Interactive site work (on request)

`acumatica-site-mcp` (facade in `web-mcp/`, local backend in `web-proxy/`, base skill `acumatica-site`) works in a live Acumatica site through the user's Chrome. It is a supporting capability, not a workflow mode.

- It never starts automatically. The user starts the backend with `web-proxy/Start.ps1`. Do not start the backend or Chrome, and do not call the site tools without an explicit request or an accepted offer.
- An explicit request for live site work is already a yes. If the tools report `backend_unavailable`, ask the user only to run `web-proxy/Start.ps1`. The install already created `web-proxy/.local/config.json`; do not invent config files, and do not ask the user to open Chrome.
- Offer a live check once when it would change a decision or remove a doubt: analyzing a support request or a bug, or testing part of a feature. For a support request take the site from its description. Otherwise ask the user for the URL. See the `acumatica-site` skill, `references/offering.md`.
- For analysis make the tab read-only (`set_tab_mode`) before reading. Edit only for testing, with the user's agreement, and never on a production site.
- It does not replace SQL, Jira, Wiki, or code evidence. Check the setup without Chrome with `web-mcp/scripts/Check-WebMcp.ps1`.
