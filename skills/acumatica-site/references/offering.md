# Offering a live site check

The site tools are interactive. They are never started by the agent on its own. Use this rule when a task could benefit from a live check, and the user has not asked for one.

## When an offer is appropriate

- Analyzing a support request or a bug where the behavior on a screen would remove a doubt or change a conclusion.
- Testing part of a feature on a training site.
- Not appropriate: plain SQL or code evidence, Jira or Wiki reading, pull-request review, a production site, or a task with no site to work in.

## Rule

1. Offer only when a live check would change a decision or remove a doubt. Say what it would read or do in one or two sentences. Offer once per task.
2. Name the prerequisites: the user starts the backend (`web-proxy/Start.ps1` in a workspace), and a site is known. For a support request take the site from the request description. In every other case ask the user for the URL. Never guess a URL.
3. Wait for an explicit yes. A request to analyze or test something is not a yes to a live check. A request that asks for the live work itself (for example "reproduce the steps of the request in the site") is already a yes: do not ask again.
4. After a yes, work through this skill. For analysis (a support request or a bug) call `set_tab_mode(tab_id, "read_only")` first. Edit only when the task is testing and the user agreed to it.
5. Report what was observed, cite `get_evidence`, and note what could not be verified.
6. If the tools are missing, the backend is down (`backend_unavailable`), or the policy refuses the step, say so, name the one thing the user must do (see `results.md`) and continue with the other evidence. Never start the backend or Chrome, and do not look for another browser channel.
