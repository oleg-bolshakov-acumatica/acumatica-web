# Web MCP feedback

Append each distinct toolkit finding to `.session-notes/web-mcp/feedback.md` in the workspace root as you work. Create the directory and start the file with `# Web MCP feedback` when the first finding occurs. Use the same file across tasks and preserve existing entries.

Record a problem that affects use of Web MCP, such as a tool that failed to recognize a visible control, an ambiguous or incomplete result, or an unexpected wait that required a workaround. Keep application defects and the business investigation in their own task notes.

Use a short entry with the date, tool and observed state or error code, expected behavior, and the workaround or remaining blocker. Include a ScreenID, build, client, or sanitized evidence reference when it helps reproduce the issue. Describe each distinct finding once per session and add the outcome when a workaround is verified. Omit credentials, tokens, cookies, raw payloads, and customer data.

Search the feedback log for an existing finding first. Append the new observation under the same ID. Record the toolkit version, number of attempts, and `backend_ms` when available. Describe whether the evidence points to the toolkit, site setup, user rights, or an unverified cause.

Include the independently reread result for a disputed write. If a later observation changes the diagnosis, add the correction to the original entry with the evidence that resolved it.

If a delegated operator has read-only workspace access, it returns these findings to the dispatcher. The dispatcher appends them to the shared file before reporting the result.
